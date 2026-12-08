import { type AgentDefinition, type CanUseTool, type Options, type Query, type SDKMessage, query } from "@anthropic-ai/claude-agent-sdk";
import { pushAll } from "./apns.ts";
import type { Ctx } from "./context.ts";
import { type BotRecord, type ChatRecord, addFeed, getBot, getChat, newId } from "./db.ts";
import { bad, notFound, nowIso, slug } from "./http.ts";
import { ingestCloudLearning, runRetro } from "./learning.ts";
import type { TeamBox } from "./machine.ts";
import { MODES, RUBRIC_MODEL, modeOf } from "./models.ts";
import { decideCommand, decideWrite } from "./policy.ts";
import { BUILDER_CORE, CLOUD_LEARNING, GROUP_RULES, LEAD_RULES, MACHINE_RULES, RUN_OUTPUTS_NOTE, SUBAGENT_RULES } from "./prompts.ts";
import { teamBox } from "./team.ts";

/**
 * Cloud lane, self-hosted: a run is a Claude Code agent session (Claude Agent SDK) whose process
 * runs inside the team's machine, so its Bash/Read/Write/Edit tools act on /workspace.
 * In a group chat the Lead runs the session and the other bots are its subagents.
 * Risky tool calls go through canUseTool -> the user's Allow / Deny.
 */

export const MAX_GROUP_BOTS = 5;

/** Overridable in tests (a fake SDK that yields scripted messages). */
export let runQuery: (args: { prompt: string; options: Options }) => Query = query as never;
export function setRunQuery(fn: typeof runQuery): void {
  runQuery = fn;
}

// ---------- bots & chats ----------

export async function upsertBot(ctx: Ctx, bot: BotRecord): Promise<{ ok: true }> {
  if (!bot.id || !bot.name || !bot.role) bad("bot needs id, name and role");
  await ctx.db
    .prepare(`INSERT INTO bots (id, json, updated_at) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET json = excluded.json, updated_at = excluded.updated_at`)
    .bind(bot.id, JSON.stringify(bot), nowIso())
    .run();
  return { ok: true };
}

export async function upsertChat(ctx: Ctx, chat: ChatRecord): Promise<{ ok: true }> {
  if (!chat.id || !Array.isArray(chat.botIds) || chat.botIds.length === 0) bad("chat needs id and botIds");
  if (chat.botIds.length > MAX_GROUP_BOTS) bad(`a group can have at most ${MAX_GROUP_BOTS} bots`);
  if (chat.leadId && !chat.botIds.includes(chat.leadId)) bad("lead must be a member");
  for (const id of chat.botIds) if (!(await getBot(ctx.db, id))) bad(`bot ${id} is not synced`);
  await ctx.db
    .prepare(`INSERT INTO chats (id, json, updated_at) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET json = excluded.json, updated_at = excluded.updated_at`)
    .bind(chat.id, JSON.stringify(chat), nowIso())
    .run();
  return { ok: true };
}

// ---------- who runs, with which memory ----------

export interface RunSetup {
  chat: ChatRecord;
  isGroup: boolean;
  primaryBot: BotRecord;
  members: BotRecord[]; // the Lead's teammates (group runs only)
  botIds: string[]; // bots whose memory the run touches
  storeNames: string[];
}

export async function runSetup(ctx: Ctx, chatId: string, botId?: string): Promise<RunSetup> {
  const found = await getChat(ctx.db, chatId);
  if (!found) notFound("chat not synced");
  const { chat } = found;
  const isGroup = chat.botIds.length > 1 && !botId;
  const primaryId = isGroup ? chat.leadId ?? chat.botIds[0] : botId ?? chat.botIds[0];
  if (!chat.botIds.includes(primaryId)) bad("bot is not in this chat");
  const primary = await getBot(ctx.db, primaryId);
  if (!primary) notFound("bot not synced");
  const members: BotRecord[] = [];
  if (isGroup) {
    for (const id of chat.botIds) {
      if (id === primaryId) continue;
      const b = await getBot(ctx.db, id);
      if (!b) notFound(`bot ${id} not synced`);
      members.push(b.bot);
    }
  }
  const botIds = isGroup ? chat.botIds : [primaryId];
  const storeNames = ["you", "skills", ...(chat.botIds.length > 1 ? [`team-${slug(chat.id)}`] : []), ...botIds.map((id) => `bot-${slug(id)}`)];
  return { chat, isGroup, primaryBot: primary.bot, members, botIds, storeNames };
}

function memoryNote(bot: BotRecord, chat: ChatRecord): string {
  return CLOUD_LEARNING.replaceAll("bot-<you>", `bot-${slug(bot.id)}`).replaceAll("team-<team>", `team-${slug(chat.id)}`);
}

const REPO_NOTE = "The project repository is checked out at /workspace/repo. Commit your work to a new branch named forge/<short-task-name>; never commit to the default branch. Pushing needs the user's approval.";

export function leadPrompt(s: RunSetup): string {
  const b = s.primaryBot;
  return [
    BUILDER_CORE,
    `Your name is ${b.name}. Your role: ${b.role}.`,
    b.instructions?.trim() ? `Instructions from the user for this bot:\n${b.instructions.trim()}` : "",
    MACHINE_RULES,
    s.isGroup ? LEAD_RULES : "",
    s.isGroup ? `Your team (delegate with the Agent tool, using the name as subagent_type):\n${s.members.map((m) => `- ${agentKey(m)}: ${m.name}, ${m.role}`).join("\n")}` : "",
    s.chat.goal ? `The team's locked goal: ${s.chat.goal}\nEvery step must advance it; flag and park anything off-goal.` : "",
    s.chat.repo?.url ? REPO_NOTE : "",
    RUN_OUTPUTS_NOTE,
    memoryNote(b, s.chat),
  ]
    .filter(Boolean)
    .join("\n\n");
}

export function agentKey(b: BotRecord): string {
  return slug(b.name) || slug(b.id);
}

export function memberAgents(s: RunSetup): Record<string, AgentDefinition> {
  const out: Record<string, AgentDefinition> = {};
  for (const m of s.members) {
    const mode = MODES[modeOf(m.mode)];
    out[agentKey(m)] = {
      description: `${m.name}: ${m.role}`.slice(0, 300),
      model: mode.model,
      prompt: [BUILDER_CORE, `Your name is ${m.name}. Your role: ${m.role}.`, m.instructions?.trim() ? `Instructions from the user for this bot:\n${m.instructions.trim()}` : "", GROUP_RULES, SUBAGENT_RULES, MACHINE_RULES, memoryNote(m, s.chat)]
        .filter(Boolean)
        .join("\n\n"),
      ...(m.webSearch === false ? { disallowedTools: ["WebSearch", "WebFetch"] } : {}),
    };
  }
  return out;
}

/** Local runtime: the machine's paths are real folders, not /workspace and /mnt/memory. */
export function localize(text: string, box: TeamBox): string {
  if (box.workspaceRoot === "/workspace") return text;
  return text.replaceAll("/workspace", box.workspaceRoot).replaceAll("/mnt/memory", box.memoryRoot);
}

function virtualPath(path: string, box: TeamBox): string {
  if (box.workspaceRoot === "/workspace") return path;
  if (path.startsWith(box.workspaceRoot)) return "/workspace" + path.slice(box.workspaceRoot.length);
  if (path.startsWith(box.memoryRoot)) return "/mnt/memory" + path.slice(box.memoryRoot.length);
  return path;
}

export function budgetUsd(env: Ctx["env"], usd?: number | null): number {
  const dollars = usd ?? Number(env.RUN_BUDGET_USD ?? "2");
  return Number.isFinite(dollars) && dollars > 0 ? Math.min(dollars, 50) : 2;
}

// ---------- run items (what the app shows) ----------

export interface FeedItem {
  id: string;
  kind: "message" | "handoff" | "activity" | "approval" | "status" | "loop";
  bot?: string;
  to?: string;
  text?: string;
  status?: string;
  toolUseId?: string;
  at?: string;
  /** Loop mode only (kind "loop"): see loops.ts. */
  loop?: LoopFeed;
}

export interface LoopFeed {
  phase: "plan" | "start" | "review";
  n: number;
  maxLoops: number;
  checklist?: { item: string; done: boolean; evidence: string }[];
  directions?: { bot: string; task: string }[];
  achieved?: boolean;
  spentUsd?: number;
  budgetUsd?: number;
}

function summarizeTool(name: string, input: unknown): string {
  const i = (input ?? {}) as Record<string, unknown>;
  const s = String(i.command ?? i.file_path ?? i.path ?? i.query ?? i.url ?? i.pattern ?? i.description ?? "").slice(0, 160);
  return s ? `${name}: ${s}` : name;
}

export interface NameMaps {
  primary: string;
  agents: Map<string, string>; // agent key -> bot name
  byToolUse: Map<string, string>; // Agent tool_use id -> bot name (for subagent messages)
}

/** Turn an SDK message into the items the app shows. */
export function normalizeSdkMessage(m: SDKMessage, names: NameMaps): FeedItem[] {
  const at = nowIso();
  if (m.type === "assistant") {
    const speaker = m.parent_tool_use_id ? names.byToolUse.get(m.parent_tool_use_id) ?? "Teammate" : names.primary;
    const items: FeedItem[] = [];
    const blocks = (m.message.content ?? []) as unknown as Record<string, unknown>[];
    blocks.forEach((b, i) => {
      const id = `${m.uuid}-${i}`;
      if (b.type === "text" && String(b.text ?? "").trim()) items.push({ id, kind: "message", bot: speaker, text: String(b.text).trim(), at });
      if (b.type === "tool_use") {
        const input = (b.input ?? {}) as Record<string, unknown>;
        if (b.name === "Agent" || b.name === "Task") {
          const to = names.agents.get(String(input.subagent_type ?? "")) ?? String(input.subagent_type ?? "teammate");
          names.byToolUse.set(String(b.id), to);
          items.push({ id, kind: "handoff", bot: speaker, to, text: String(input.prompt ?? input.description ?? "").slice(0, 2000), at });
        } else {
          items.push({ id, kind: "activity", bot: speaker, text: summarizeTool(String(b.name), input), at });
        }
      }
    });
    return items;
  }
  if (m.type === "result") {
    const status = m.subtype === "success" ? "done" : m.subtype === "error_max_budget_usd" ? "budget" : "failed";
    return [{ id: `${m.uuid}-result`, kind: "status", status, at }];
  }
  return [];
}

// ---------- live runs ----------

export interface Active {
  abort: AbortController;
  queue: string[];
}

const active = new Map<string, Active>();
const seqs = new Map<string, number>();

export function track(runId: string, a: Active): void {
  active.set(runId, a);
}
export function untrack(runId: string): void {
  active.delete(runId);
}

export async function emit(ctx: Ctx, runId: string, item: FeedItem): Promise<void> {
  let seq = seqs.get(runId);
  if (seq === undefined) {
    const r = await ctx.db.prepare("SELECT MAX(seq) AS s FROM run_events WHERE run_id = ?").bind(runId).first<{ s: number | null }>();
    seq = r?.s ?? 0;
  }
  seq += 1;
  seqs.set(runId, seq);
  await ctx.db.prepare("INSERT INTO run_events (run_id, seq, json) VALUES (?, ?, ?)").bind(runId, seq, JSON.stringify(item)).run();
  ctx.bus.emit(`run:${runId}`, { seq, item });
}

export const TERMINAL = ["done", "failed", "budget", "stopped", "limit"];

export async function setStatus(ctx: Ctx, runId: string, status: string): Promise<void> {
  const terminal = TERMINAL.includes(status);
  await ctx.db
    .prepare("UPDATE runs SET status = ?, finished_at = CASE WHEN ? THEN ? ELSE finished_at END WHERE id = ?")
    .bind(status, terminal ? 1 : 0, nowIso(), runId)
    .run();
}

export interface StartRunInput {
  chatId: string;
  botId?: string;
  prompt: string;
  deliverable?: boolean;
  budgetUsd?: number;
}

export interface RunRow {
  id: string;
  chat_id: string;
  bot_id: string | null;
  solo_bot_id: string | null;
  kind: string;
  status: string;
  title: string | null;
  session_id: string | null;
  cost_usd: number;
  created_at: string;
}

export async function getRun(ctx: Ctx, runId: string): Promise<RunRow> {
  const r = await ctx.db.prepare("SELECT * FROM runs WHERE id = ?").bind(runId).first<RunRow>();
  if (!r) notFound("run not found");
  return r;
}

/** Start a cloud run on the team machine. Returns at once; the work continues in the background. */
export async function startRun(ctx: Ctx, input: StartRunInput, kind: "run" | "routine" = "run", title?: string): Promise<{ runId: string }> {
  if (!input.prompt?.trim()) bad("prompt required");
  const setup = await runSetup(ctx, input.chatId, input.botId);
  const runId = newId("run");
  const t = (title ?? input.prompt).slice(0, 120);
  await ctx.db
    .prepare("INSERT INTO runs (id, chat_id, bot_id, solo_bot_id, kind, status, title, created_at) VALUES (?, ?, ?, ?, ?, 'running', ?, ?)")
    .bind(runId, input.chatId, setup.primaryBot.id, input.botId ?? null, kind, t, nowIso())
    .run();
  await addFeed(ctx.db, input.chatId, "status", { runId, status: "running", title: kind === "routine" ? `Routine: ${t}` : t });
  const a: Active = { abort: new AbortController(), queue: [] };
  active.set(runId, a);
  ctx.defer(execute(ctx, runId, setup, input.prompt.trim(), { deliverable: !!input.deliverable, budget: budgetUsd(ctx.env, input.budgetUsd) }, a));
  return { runId };
}

export async function prepareRepo(ctx: Ctx, box: TeamBox, chat: ChatRecord): Promise<void> {
  if (!chat.repo?.url) return;
  if (!/^https:\/\/[A-Za-z0-9.-]+\/[\w.\-/]+$/.test(chat.repo.url)) return;
  const auth = ctx.env.GITHUB_TOKEN && chat.repo.url.startsWith("https://github.com/") ? `-c http.extraHeader="Authorization: Basic ${Buffer.from(`x-access-token:${ctx.env.GITHUB_TOKEN}`).toString("base64")}" ` : "";
  const branch = chat.repo.branch && /^[\w./-]+$/.test(chat.repo.branch) ? `-b ${chat.repo.branch} ` : "";
  const repoDir = localize("/workspace/repo", box);
  await ctx.runtime.shell(box, `[ -d ${repoDir}/.git ] || git ${auth}clone --depth 50 ${branch}${chat.repo.url} ${repoDir}`, { timeoutS: 600 });
}

async function execute(ctx: Ctx, runId: string, setup: RunSetup, prompt: string, opts: { deliverable: boolean; budget: number; resume?: string }, a: Active): Promise<void> {
  let status = "failed";
  let token: string | null = null;
  try {
    const { box } = await teamBox(ctx, setup.chat.id);
    await prepareRepo(ctx, box, setup.chat);
    token = ctx.runTokens.issue(runId, setup.chat.id);
    const rubric = opts.deliverable ? await draftRubric(ctx, prompt) : null;
    let next: string | null = rubric ? `${prompt}\n\nYour work will be checked against this rubric:\n${rubric}` : prompt;
    let resume = opts.resume ?? (await getRun(ctx, runId)).session_id ?? undefined;
    let reviews = 0;
    let spent = 0;
    while (next) {
      const r = await oneQuery(ctx, runId, setup, box, token, localize(next, box), resume, a, opts.budget - spent);
      spent += r.cost;
      resume = r.sessionId ?? resume;
      status = r.status;
      if (status === "done" && rubric && reviews < 2) {
        const grade = await gradeAgainstRubric(ctx, rubric, r.finalText);
        if (!grade.pass) {
          reviews++;
          await emit(ctx, runId, { id: newId("rev"), kind: "message", bot: "Reviewer", text: `Not done yet:\n${grade.missing}`, at: nowIso() });
          next = `A reviewer checked your work against the rubric and found these gaps:\n${grade.missing}\nFix them, verify, then report again.`;
          continue;
        }
      }
      next = status === "done" || status === "waiting" ? a.queue.shift() ?? null : null;
      if (next) {
        await setStatus(ctx, runId, "running");
        await emit(ctx, runId, { id: newId("usr"), kind: "status", status: "running", at: nowIso() });
      }
    }
    if (a.abort.signal.aborted) status = "stopped";
  } catch (e) {
    status = a.abort.signal.aborted ? "stopped" : "failed";
    if (!a.abort.signal.aborted) {
      console.error("run failed", runId, e);
      await emit(ctx, runId, { id: newId("err"), kind: "status", status: "failed", text: String((e as Error).message ?? e).slice(0, 500), at: nowIso() });
    }
  } finally {
    active.delete(runId);
    if (token) ctx.runTokens.revoke(token);
  }
  await setStatus(ctx, runId, status);
  if (status === "stopped") await emit(ctx, runId, { id: newId("stp"), kind: "status", status: "stopped", at: nowIso() });
  ctx.bus.emit(`run-end:${runId}`);
  await settle(ctx, runId, setup, status).catch((e) => console.error("settle failed", runId, e));
}

const HEADLESS_DISALLOWED = ["AskUserQuestion", "EnterPlanMode", "ExitPlanMode", "CronCreate", "CronDelete", "CronList", "RemoteTrigger", "ScheduleWakeup", "PushNotification", "EnterWorktree", "ExitWorktree"];

/**
 * Only Claude Code's own settings reach the agent process: never the server's environment.
 * Default: a per-run token for this server's model gateway (the provider key never enters the machine).
 * With `subscription` (a `claude setup-token` token), Claude Code signs in with the user's Claude plan and talks
 * to Anthropic directly; no API key is set, since `claude -p` would prefer it over the subscription.
 */
export function agentEnv(sdkEnv: Record<string, string | undefined>, token: string, internalUrl: string, configDir: string, subscription?: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(sdkEnv)) {
    if (v === undefined) continue;
    if (k === "CLAUDE_CODE_OAUTH_TOKEN") continue; // only ever the one passed in below
    if (/^(CLAUDE_CODE_|CLAUDE_AGENT_SDK|CLAUDECODE$|DISABLE_|MAX_THINKING_TOKENS$|BASH_)/.test(k)) out[k] = v;
  }
  if (subscription) {
    out.CLAUDE_CODE_OAUTH_TOKEN = subscription;
  } else {
    out.ANTHROPIC_API_KEY = token;
    out.ANTHROPIC_BASE_URL = internalUrl;
  }
  out.CLAUDE_CONFIG_DIR = configDir;
  out.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = "1";
  out.DISABLE_AUTOUPDATER = "1";
  out.ANTHROPIC_DEFAULT_HAIKU_MODEL = MODES.fast.model;
  out.ANTHROPIC_DEFAULT_SONNET_MODEL = MODES.build.model;
  out.ANTHROPIC_DEFAULT_OPUS_MODEL = MODES.deep.model;
  return out;
}

export async function oneQuery(
  ctx: Ctx,
  runId: string,
  setup: RunSetup,
  box: TeamBox,
  token: string,
  prompt: string,
  resume: string | undefined,
  a: Active,
  budget: number,
  onSession?: (sessionId: string) => Promise<void>,
): Promise<{ status: string; sessionId?: string; cost: number; finalText: string }> {
  const lead = setup.primaryBot;
  const mode = MODES[modeOf(lead.mode)];
  const names: NameMaps = { primary: lead.name, agents: new Map(setup.members.map((m) => [agentKey(m), m.name])), byToolUse: new Map() };
  const policy = lead.machine;

  const canUseTool: CanUseTool = async (toolName, input, { signal }) => {
    let decision;
    if (toolName === "Bash") decision = decideCommand(policy, String(input.command ?? ""));
    else if (["Write", "Edit", "MultiEdit", "NotebookEdit"].includes(toolName)) decision = decideWrite(policy, virtualPath(String(input.file_path ?? input.notebook_path ?? ""), box));
    else decision = policy === "off" && toolName !== "Read" && toolName !== "Glob" && toolName !== "Grep" ? { action: "deny" as const, reason: "machine access is off for this bot" } : { action: "allow" as const };
    if (decision.action === "allow") return { behavior: "allow", updatedInput: input };
    if (decision.action === "deny") return { behavior: "deny", message: `Not allowed: ${decision.reason}.` };
    const shown = toolName === "Bash" ? String(input.command ?? "") : `${toolName} ${String(input.file_path ?? input.notebook_path ?? "")}`;
    await setStatus(ctx, runId, "waiting");
    const allowed = await ctx.approvals.request(
      { chatId: setup.chat.id, runId, botId: lead.id, botName: lead.name, tool: toolName === "Bash" ? "bash" : toolName, command: shown, reason: decision.reason },
      (id) => void emit(ctx, runId, { id, kind: "approval", bot: lead.name, toolUseId: id, text: `${decision.reason}: ${shown}`.slice(0, 600), at: nowIso() }),
      signal,
    );
    await setStatus(ctx, runId, "running");
    return allowed ? { behavior: "allow", updatedInput: input } : { behavior: "deny", message: "The user did not approve this command (denied or no answer in 10 minutes). Find another way, or explain what you need and why." };
  };

  const configDir = localize("/workspace/.forge/claude", box);
  const options: Options = {
    cwd: box.workspaceRoot,
    model: mode.model,
    effort: mode.effort,
    systemPrompt: { type: "preset", preset: "claude_code", append: localize(leadPrompt(setup), box) },
    agents: setup.isGroup ? memberAgents(setup) : undefined,
    permissionMode: "default",
    canUseTool,
    settingSources: [], // never load settings from the workspace: a bot could grant itself permissions there
    disallowedTools: [...HEADLESS_DISALLOWED, ...(lead.webSearch === false ? ["WebSearch", "WebFetch"] : [])],
    maxBudgetUsd: Math.max(0.05, budget),
    abortController: a.abort,
    resume,
    pathToClaudeCodeExecutable: ctx.agentBin,
    env: { CLAUDE_CONFIG_DIR: configDir },
    spawnClaudeCodeProcess: (o) => {
      const file = o.command === ctx.agentBin || o.command.endsWith("/claude") ? ctx.runtime.agentBinary(ctx.agentBin) : o.command;
      const child = ctx.runtime.spawnIn(box, file, o.args, { cwd: box.workspaceRoot, env: agentEnv(o.env, token, ctx.internalUrl, configDir, ctx.env.CLAUDE_CODE_OAUTH_TOKEN) });
      child.stderr?.on("data", (d: Buffer) => process.env.FORGE_DEBUG && process.stderr.write(`[run ${runId}] ${d}`));
      o.signal?.addEventListener("abort", () => child.kill("SIGTERM"), { once: true });
      return child as never;
    },
  };

  let sessionId: string | undefined;
  let status = "failed";
  let cost = 0;
  let finalText = "";
  const q = runQuery({ prompt, options });
  for await (const m of q) {
    if ("session_id" in m && m.session_id && !sessionId) {
      sessionId = m.session_id;
      if (onSession) await onSession(sessionId);
      else await ctx.db.prepare("UPDATE runs SET session_id = ? WHERE id = ?").bind(sessionId, runId).run();
    }
    for (const item of normalizeSdkMessage(m, names)) await emit(ctx, runId, item);
    if (m.type === "result") {
      status = m.subtype === "success" ? "done" : m.subtype === "error_max_budget_usd" ? "budget" : "failed";
      cost = m.total_cost_usd ?? 0;
      if (m.subtype === "success") finalText = m.result ?? "";
      await ctx.db.prepare("UPDATE runs SET cost_usd = cost_usd + ? WHERE id = ?").bind(cost, runId).run();
    }
  }
  return { status, sessionId, cost, finalText };
}

/** Live run items as SSE for the app: replays what already happened, then follows. */
export async function streamRun(ctx: Ctx, runId: string, signal?: AbortSignal): Promise<Response> {
  await getRun(ctx, runId);
  const enc = new TextEncoder();
  let cleanup = () => {};
  const body = new ReadableStream<Uint8Array>({
    async start(controller) {
      let last = 0;
      const buffered: { seq: number; item: FeedItem }[] = [];
      let live = false;
      let closed = false;
      const close = () => {
        if (closed) return;
        closed = true;
        cleanup();
        try {
          controller.close();
        } catch {
          // already closed
        }
      };
      const send = (seq: number, item: FeedItem) => {
        if (seq <= last || closed) return;
        last = seq;
        controller.enqueue(enc.encode(`id: ${seq}\ndata: ${JSON.stringify(item)}\n\n`));
      };
      const onEvent = (e: { seq: number; item: FeedItem }) => (live ? send(e.seq, e.item) : buffered.push(e));
      ctx.bus.on(`run:${runId}`, onEvent);
      const onEnd = () => close();
      ctx.bus.on(`run-end:${runId}`, onEnd);
      const ping = setInterval(() => !closed && controller.enqueue(enc.encode(": ping\n\n")), 15_000);
      cleanup = () => {
        clearInterval(ping);
        ctx.bus.off(`run:${runId}`, onEvent);
        ctx.bus.off(`run-end:${runId}`, onEnd);
      };
      signal?.addEventListener("abort", close, { once: true });
      const rows = (await ctx.db.prepare("SELECT seq, json FROM run_events WHERE run_id = ? ORDER BY seq").bind(runId).all<{ seq: number; json: string }>()).results;
      for (const r of rows) send(r.seq, JSON.parse(r.json) as FeedItem);
      live = true;
      for (const e of buffered) send(e.seq, e.item);
      if (!active.has(runId)) close(); // finished before we connected: the replay was everything
    },
    cancel() {
      cleanup();
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache" } });
}

export async function confirmTool(ctx: Ctx, runId: string, toolUseId: string, allow: boolean): Promise<void> {
  const a = await ctx.approvals.get(toolUseId);
  if (a.run_id !== runId) bad("approval does not belong to this run");
  await ctx.approvals.decide(toolUseId, allow);
}

export async function replyToRun(ctx: Ctx, runId: string, text: string): Promise<void> {
  if (!text.trim()) bad("text required");
  const run = await getRun(ctx, runId);
  const a = active.get(runId);
  if (a) {
    a.queue.push(text.trim()); // picked up as soon as the current turn ends
    return;
  }
  if (!run.session_id) bad("this run never started a session");
  const setup = await runSetup(ctx, run.chat_id, run.solo_bot_id ?? undefined);
  const next: Active = { abort: new AbortController(), queue: [] };
  active.set(runId, next);
  await setStatus(ctx, runId, "running");
  await emit(ctx, runId, { id: newId("usr"), kind: "status", status: "running", at: nowIso() });
  ctx.defer(execute(ctx, runId, setup, text.trim(), { deliverable: false, budget: budgetUsd(ctx.env), resume: run.session_id }, next));
}

export async function stopRun(ctx: Ctx, runId: string): Promise<void> {
  await getRun(ctx, runId);
  active.get(runId)?.abort.abort();
}

export function abortRun(runId: string): void {
  active.get(runId)?.abort.abort();
}

export function isActive(runId: string): boolean {
  return active.has(runId);
}

/** Runs that were in flight when the server stopped can't continue: mark them. */
export async function failInterruptedRuns(ctx: Ctx): Promise<number> {
  const r = await ctx.db.prepare("UPDATE runs SET status = 'failed', finished_at = ? WHERE status IN ('running', 'waiting')").bind(nowIso()).run();
  return r.meta.changes;
}

// ---------- after a run ----------

export async function settle(ctx: Ctx, runId: string, setup: RunSetup, status: string, push?: { title: string; body: string }): Promise<void> {
  const run = await getRun(ctx, runId);
  const items = (await ctx.db.prepare("SELECT json FROM run_events WHERE run_id = ? ORDER BY seq").bind(runId).all<{ json: string }>()).results.map((r) => JSON.parse(r.json) as FeedItem);
  const already = await ctx.db.prepare("SELECT value FROM kv WHERE key = ?").bind(`fed:${runId}`).first<{ value: string }>();
  const skip = Number(already?.value ?? 0);
  let n = 0;
  for (const item of items) {
    n++;
    if (n <= skip || item.kind === "activity" || item.kind === "approval" || (item.kind === "loop" && item.loop?.phase === "start")) continue;
    await addFeed(ctx.db, run.chat_id, item.kind, { runId, ...item });
  }
  await ctx.db.prepare("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value").bind(`fed:${runId}`, String(n)).run();
  await addFeed(ctx.db, run.chat_id, "status", { runId, id: `${runId}-${status}-${n}`, kind: "status", status });

  const botName = setup.primaryBot.name;
  const lastMessage = [...items].reverse().find((i) => i.kind === "message");
  const title = status === "budget" ? `${botName} hit the run budget` : status === "failed" ? `${botName}'s run failed` : status === "stopped" ? `${botName} stopped` : `${botName} finished`;
  await pushAll(ctx.env, ctx.db, { title: push?.title ?? title, body: push?.body ?? lastMessage?.text ?? "Open Forge to see the result.", chatId: run.chat_id, runId }).catch((e) => console.warn("push failed", e));

  if (status === "done" || status === "budget" || status === "limit") {
    await ingestCloudLearning(ctx, { chatId: run.chat_id, storeNames: setup.storeNames, botIds: setup.botIds });
    const transcript = items
      .filter((i) => i.kind === "message" || i.kind === "handoff")
      .map((i) => (i.kind === "handoff" ? `[${i.bot} -> ${i.to}]: ${i.text}` : `[${i.bot}]: ${i.text}`))
      .join("\n\n");
    if (transcript) await runRetro(ctx, { chatId: run.chat_id, transcript, signals: `cloud run ended with status ${status}` });
  }
}

// ---------- deliverables: rubric and review ----------

export async function draftRubric(ctx: Ctx, task: string): Promise<string> {
  const res = await ctx.client.messages.create({
    model: RUBRIC_MODEL,
    max_tokens: 1200,
    output_config: { effort: "low" },
    system:
      "Write a grading rubric for the deliverable described. 5-8 bullet points, each a concrete, independently checkable criterion (file exists at a path, contains X, tests pass, no placeholders). Output only the bullets.",
    messages: [{ role: "user", content: task.slice(0, 4000) }],
  });
  const text = res.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("").trim();
  return text || "- The deliverable fully satisfies the request\n- Outputs are saved under /workspace/outputs/\n- No placeholders or TODOs remain";
}

const GRADE_SCHEMA = {
  type: "object",
  additionalProperties: false,
  required: ["pass", "missing"],
  properties: { pass: { type: "boolean" }, missing: { type: "string", description: "bullet list of unmet criteria; empty when pass" } },
} as const;

export async function gradeAgainstRubric(ctx: Ctx, rubric: string, report: string): Promise<{ pass: boolean; missing: string }> {
  try {
    const res = await ctx.client.messages.create({
      model: RUBRIC_MODEL,
      max_tokens: 1500,
      output_config: { effort: "low", format: { type: "json_schema", schema: GRADE_SCHEMA as unknown as Record<string, unknown> } },
      system: "You review a builder's final report against a rubric. Pass only if the report gives concrete evidence for every criterion. Be strict and brief.",
      messages: [{ role: "user", content: `<rubric>\n${rubric}\n</rubric>\n\n<report>\n${report.slice(0, 20000)}\n</report>` }],
    });
    const text = res.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("");
    const out = JSON.parse(text) as { pass: boolean; missing: string };
    return { pass: !!out.pass, missing: out.missing || "(unspecified)" };
  } catch {
    return { pass: true, missing: "" }; // a reviewer failure shouldn't keep the run going forever
  }
}

