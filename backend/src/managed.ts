import type Anthropic from "@anthropic-ai/sdk";
import { ensureStore } from "./brain";
import { BotRecord, ChatRecord, addFeed, getBot, getChat, kvGet, kvSet, newId } from "./db";
import type { Env } from "./env";
import { bad, notFound, nowIso, slug } from "./http";
import { MODES, RUBRIC_MODEL, modeOf } from "./models";
import { BUILDER_CORE, CLOUD_LEARNING, GROUP_RULES, LEAD_RULES, SUBAGENT_RULES } from "./prompts";

/**
 * Cloud lane: every bot is a persisted Managed Agent (Anthropic hosts the loop and a sandbox per
 * session: bash, files, web). A group chat gets its own Lead agent whose roster is the other bots.
 */

export interface Ctx {
  client: Anthropic;
  db: D1Database;
  env: Env;
}

type AgentParams = Anthropic.Beta.Agents.AgentCreateParams;

export const MAX_GROUP_BOTS = 5; // 3 shared stores + one per bot must fit the 8-store session limit

export async function ensureEnvironment(ctx: Ctx): Promise<string> {
  const cached = await kvGet(ctx.db, "environment_id");
  if (cached) return cached;
  const env = await ctx.client.beta.environments.create({
    name: "forge-cloud",
    // Builders need package registries, git hosts and the open web for research.
    config: { type: "cloud", networking: { type: "unrestricted" } },
  });
  await kvSet(ctx.db, "environment_id", env.id);
  return env.id;
}

function toolset(webSearch: boolean): AgentParams["tools"] {
  return [
    {
      type: "agent_toolset_20260401",
      default_config: { enabled: true, permission_policy: { type: "auto" } },
      configs: [
        { name: "web_search", enabled: webSearch },
        { name: "web_fetch", enabled: webSearch },
      ],
    },
  ];
}

export function botSystemPrompt(bot: BotRecord, opts: { inGroup: boolean }): string {
  const parts = [BUILDER_CORE, `Your name is ${bot.name}. Your role: ${bot.role}.`];
  if (bot.instructions?.trim()) parts.push(`Instructions from the user for this bot:\n${bot.instructions.trim()}`);
  if (opts.inGroup) parts.push(GROUP_RULES, SUBAGENT_RULES);
  parts.push(CLOUD_LEARNING.replaceAll("bot-<you>", `bot-${slugId(bot.id)}`));
  return parts.join("\n\n");
}

export const slugId = slug;

function agentParams(bot: BotRecord, system: string, extra: Partial<AgentParams> = {}): AgentParams {
  const mode = MODES[modeOf(bot.mode)];
  return {
    name: bot.name.slice(0, 64),
    description: `${bot.role}`.slice(0, 500),
    model: { id: mode.model, effort: mode.effort },
    system,
    tools: toolset(bot.webSearch !== false),
    metadata: { forge_bot_id: bot.id },
    ...extra,
  };
}

/** Create or update the bot's Managed Agent (an update bumps its version). */
export async function upsertBotAgent(ctx: Ctx, bot: BotRecord): Promise<{ agentId: string; version: number }> {
  if (!bot.id || !bot.name || !bot.role) bad("bot needs id, name and role");
  const existing = await getBot(ctx.db, bot.id);
  const params = agentParams(bot, botSystemPrompt(bot, { inGroup: true }));
  let agent: Anthropic.Beta.Agents.BetaManagedAgentsAgent;
  if (existing?.row.agent_id) {
    agent = await ctx.client.beta.agents.update(existing.row.agent_id, params);
  } else {
    agent = await ctx.client.beta.agents.create(params);
  }
  const store = await ensureStore(ctx.client, ctx.db, "bot", bot.id);
  await ctx.db
    .prepare(
      `INSERT INTO bots (id, json, agent_id, agent_version, memory_store_id, updated_at) VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET json = excluded.json, agent_id = excluded.agent_id, agent_version = excluded.agent_version,
         memory_store_id = excluded.memory_store_id, updated_at = excluded.updated_at`,
    )
    .bind(bot.id, JSON.stringify(bot), agent.id, agent.version, store.id, nowIso())
    .run();
  return { agentId: agent.id, version: agent.version };
}

/** Save the chat (title, members, lead, goal). Group chats get a Lead agent with the others as roster. */
export async function upsertChat(ctx: Ctx, chat: ChatRecord): Promise<{ leadAgentId: string | null }> {
  if (!chat.id || !Array.isArray(chat.botIds) || chat.botIds.length === 0) bad("chat needs id and botIds");
  if (chat.botIds.length > MAX_GROUP_BOTS) bad(`a group can have at most ${MAX_GROUP_BOTS} bots`);
  const existing = await getChat(ctx.db, chat.id);
  let leadAgentId: string | null = existing?.row.lead_agent_id ?? null;
  let leadVersion: number | null = existing?.row.lead_agent_version ?? null;
  const team = chat.botIds.length > 1 ? await ensureStore(ctx.client, ctx.db, "team", chat.id) : null;

  if (chat.botIds.length > 1) {
    const leadId = chat.leadId ?? chat.botIds[0];
    const lead = await getBot(ctx.db, leadId);
    if (!lead) bad(`lead bot ${leadId} is not synced`);
    const roster: { name: string; agentId: string; role: string }[] = [];
    for (const id of chat.botIds) {
      if (id === leadId) continue;
      const b = await getBot(ctx.db, id);
      if (!b?.row.agent_id) bad(`bot ${id} is not synced`);
      roster.push({ name: b.bot.name, agentId: b.row.agent_id, role: b.bot.role });
    }
    const system = [
      BUILDER_CORE,
      `Your name is ${lead.bot.name}. Your role: ${lead.bot.role}.`,
      lead.bot.instructions?.trim() ? `Instructions from the user for this bot:\n${lead.bot.instructions.trim()}` : "",
      LEAD_RULES,
      `Your team:\n${roster.map((r) => `- ${r.name}: ${r.role}`).join("\n")}`,
      chat.goal ? `The team's locked goal: ${chat.goal}\nEvery step must advance it; flag and park anything off-goal.` : "",
      CLOUD_LEARNING.replaceAll("bot-<you>", `bot-${slugId(lead.bot.id)}`),
    ]
      .filter(Boolean)
      .join("\n\n");
    const params = agentParams(lead.bot, system, {
      name: `${lead.bot.name} (lead: ${chat.title})`.slice(0, 64),
      metadata: { forge_chat_id: chat.id, forge_bot_id: lead.bot.id },
      multiagent: {
        type: "multiagent_20261001",
        subagents: {
          type: "enabled",
          predefined_agents: [...roster.map((r) => r.agentId), { type: "self" }],
          inline_agents: { type: "disabled" },
        },
        workflows: { type: "enabled", predefined_agents: roster.map((r) => r.agentId), inline_agents: { type: "disabled" } },
      },
    });
    const agent = leadAgentId ? await ctx.client.beta.agents.update(leadAgentId, params) : await ctx.client.beta.agents.create(params);
    leadAgentId = agent.id;
    leadVersion = agent.version;
  }

  await ctx.db
    .prepare(
      `INSERT INTO chats (id, json, lead_agent_id, lead_agent_version, team_store_id, updated_at) VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET json = excluded.json, lead_agent_id = excluded.lead_agent_id,
         lead_agent_version = excluded.lead_agent_version, team_store_id = excluded.team_store_id, updated_at = excluded.updated_at`,
    )
    .bind(chat.id, JSON.stringify(chat), leadAgentId, leadVersion, team?.id ?? null, nowIso())
    .run();
  return { leadAgentId };
}

type SessionResource = NonNullable<Anthropic.Beta.Sessions.SessionCreateParams["resources"]>[number];

/** Which agent runs a chat's cloud work, and which memory stores it mounts. */
export async function sessionSetup(ctx: Ctx, chatId: string, botId?: string) {
  const found = await getChat(ctx.db, chatId);
  if (!found) notFound("chat not synced");
  const { chat, row } = found;
  const isGroup = chat.botIds.length > 1 && !botId;
  let agentId: string;
  let primaryBot: BotRecord;
  if (isGroup) {
    if (!row.lead_agent_id) bad("group lead agent missing; save the chat again");
    agentId = row.lead_agent_id;
    const lead = await getBot(ctx.db, chat.leadId ?? chat.botIds[0]);
    if (!lead) notFound("lead bot not synced");
    primaryBot = lead.bot;
  } else {
    const b = await getBot(ctx.db, botId ?? chat.botIds[0]);
    if (!b?.row.agent_id) notFound("bot not synced");
    agentId = b.row.agent_id;
    primaryBot = b.bot;
  }

  const you = await ensureStore(ctx.client, ctx.db, "you");
  const skills = await ensureStore(ctx.client, ctx.db, "skills");
  const resources: SessionResource[] = [
    { type: "memory_store", memory_store_id: you.id, access: "read_write", instructions: "What the user prefers and is working on. Check before starting; record new preferences and corrections." },
    { type: "memory_store", memory_store_id: skills.id, access: "read_only", instructions: "Proven procedures. Read INDEX.md first and follow any skill that matches the task." },
  ];
  const storeNames = [you.name, skills.name];
  if (chat.botIds.length > 1) {
    const team = await ensureStore(ctx.client, ctx.db, "team", chat.id);
    resources.push({ type: "memory_store", memory_store_id: team.id, access: "read_write", instructions: "This team's decisions, plan state and lessons." });
    storeNames.push(team.name);
  }
  const botIds = isGroup ? chat.botIds : [primaryBot.id];
  for (const id of botIds) {
    const store = await ensureStore(ctx.client, ctx.db, "bot", id);
    const b = await getBot(ctx.db, id);
    resources.push({
      type: "memory_store",
      memory_store_id: store.id,
      access: "read_write",
      instructions: `${b?.bot.name ?? id}'s own lessons and notes; skill drafts go in skill-drafts/.`,
    });
    storeNames.push(store.name);
  }
  if (chat.repo?.url && ctx.env.GITHUB_TOKEN) {
    resources.push({
      type: "github_repository",
      url: chat.repo.url,
      mount_path: "/workspace/repo",
      authorization_token: ctx.env.GITHUB_TOKEN,
      ...(chat.repo.branch ? { checkout: { type: "branch", name: chat.repo.branch } } : {}),
    } as SessionResource);
  }
  return { chat, agentId, primaryBot, resources, storeNames, botIds };
}

export function budgetCents(env: Env, usd?: number): string {
  const dollars = usd ?? Number(env.RUN_BUDGET_USD ?? "2");
  const safe = Number.isFinite(dollars) && dollars > 0 ? Math.min(dollars, 50) : 2;
  return String(Math.round(safe * 100));
}

export interface StartRunInput {
  chatId: string;
  botId?: string;
  prompt: string;
  deliverable?: boolean;
  budgetUsd?: number;
}

const REPO_NOTE = "A project repository is mounted at /workspace/repo. Commit your work to a new branch named forge/<short-task-name> and push it; never push to the default branch.";

/** Start a cloud run (a Managed Agents session) for a chat. */
export async function startRun(ctx: Ctx, input: StartRunInput): Promise<{ runId: string }> {
  if (!input.prompt?.trim()) bad("prompt required");
  const setup = await sessionSetup(ctx, input.chatId, input.botId);
  const environmentId = await ensureEnvironment(ctx);
  const text = [input.prompt.trim(), setup.chat.repo?.url && ctx.env.GITHUB_TOKEN ? REPO_NOTE : "", setup.chat.goal ? `(Locked goal: ${setup.chat.goal})` : ""]
    .filter(Boolean)
    .join("\n\n");
  const kickoff: NonNullable<Anthropic.Beta.Sessions.SessionCreateParams["initial_events"]>[number] = input.deliverable
    ? { type: "user.define_outcome", description: text, rubric: { type: "text", content: await draftRubric(ctx, input.prompt) }, max_iterations: 3 }
    : { type: "user.message", content: [{ type: "text", text }] };

  const session = await ctx.client.beta.sessions.create({
    agent: setup.agentId,
    environment_id: environmentId,
    title: input.prompt.slice(0, 80),
    resources: setup.resources,
    budget: { type: "limit", max_list_cost: { amount: budgetCents(ctx.env, input.budgetUsd), currency: "USD" } },
    metadata: { forge_chat_id: input.chatId },
    initial_events: [kickoff],
  });
  await ctx.db
    .prepare("INSERT INTO runs (id, chat_id, bot_id, solo_bot_id, kind, status, title, created_at) VALUES (?, ?, ?, ?, 'run', 'running', ?, ?)")
    .bind(session.id, input.chatId, setup.primaryBot.id, input.botId ?? null, input.prompt.slice(0, 120), nowIso())
    .run();
  await addFeed(ctx.db, input.chatId, "status", { runId: session.id, status: "running", title: input.prompt.slice(0, 120) });
  return { runId: session.id };
}

/** A short gradeable rubric for a deliverable, so the run iterates until it's right. */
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
  return text || "- The deliverable fully satisfies the request\n- Outputs are saved under /mnt/session/outputs/\n- No placeholders or TODOs remain";
}

// ---------- events -> app-friendly items ----------

export interface FeedItem {
  id: string;
  kind: "message" | "handoff" | "activity" | "approval" | "status";
  bot?: string;
  to?: string;
  text?: string;
  status?: string;
  toolUseId?: string;
  at?: string;
}

function textOf(content: unknown): string {
  if (!Array.isArray(content)) return "";
  return content
    .map((b) => (b && typeof b === "object" && (b as { type?: string }).type === "text" ? String((b as { text?: string }).text ?? "") : ""))
    .join("")
    .trim();
}

function summarizeTool(name: string, input: unknown): string {
  const i = (input ?? {}) as Record<string, unknown>;
  const s = String(i.command ?? i.path ?? i.file_path ?? i.query ?? i.url ?? i.pattern ?? "").slice(0, 120);
  return s ? `${name}: ${s}` : name;
}

/** Normalize a raw session event; returns null for events the app doesn't show. */
export function normalizeEvent(e: Record<string, unknown>, primaryBotName: string): FeedItem | null {
  const id = String(e.id ?? "");
  const at = typeof e.processed_at === "string" ? e.processed_at : undefined;
  switch (e.type) {
    case "agent.message": {
      const text = textOf(e.content);
      return text ? { id, kind: "message", bot: primaryBotName, text, at } : null;
    }
    case "agent.thread_message_sent":
      return { id, kind: "handoff", bot: primaryBotName, to: String(e.to_agent_name ?? ""), text: textOf(e.content), at };
    case "agent.thread_message_received": {
      const from = String(e.from_agent_name ?? "");
      if (from.startsWith("anthropic.")) return null; // advisor consultations
      const text = textOf(e.content);
      return text ? { id, kind: "message", bot: from, text, at } : null;
    }
    case "agent.tool_use":
    case "agent.mcp_tool_use": {
      const item: FeedItem = { id, kind: "activity", bot: primaryBotName, text: summarizeTool(String(e.name ?? "tool"), e.input), at };
      if (e.evaluated_permission === "ask") return { ...item, kind: "approval", toolUseId: id };
      return item;
    }
    case "session.status_idle": {
      const reason = (e.stop_reason as { type?: string } | undefined)?.type ?? "end_turn";
      const status = reason === "requires_action" ? "waiting" : reason === "budget_reached" ? "budget" : reason === "retries_exhausted" ? "failed" : "done";
      return { id, kind: "status", status, at };
    }
    case "session.status_terminated":
      return { id, kind: "status", status: "failed", at };
    case "session.status_running":
      return { id, kind: "status", status: "running", at };
    default:
      return null;
  }
}

export async function listRunEvents(ctx: Ctx, runId: string, afterId?: string | null): Promise<Record<string, unknown>[]> {
  const all: Record<string, unknown>[] = [];
  for await (const e of ctx.client.beta.sessions.events.list(runId)) all.push(e as unknown as Record<string, unknown>);
  if (!afterId) return all;
  const i = all.findIndex((e) => e.id === afterId);
  return i >= 0 ? all.slice(i + 1) : all;
}

export async function runPrimaryBotName(ctx: Ctx, runId: string): Promise<{ chatId: string; botName: string; createdAt: string; ingestedUntil: string | null; kind: string }> {
  const run = await ctx.db.prepare("SELECT * FROM runs WHERE id = ?").bind(runId).first<{ chat_id: string; bot_id: string | null; created_at: string; ingested_until: string | null; kind: string }>();
  if (!run) notFound("run not found");
  const bot = run.bot_id ? await getBot(ctx.db, run.bot_id) : null;
  return { chatId: run.chat_id, botName: bot?.bot.name ?? "Bot", createdAt: run.created_at, ingestedUntil: run.ingested_until, kind: run.kind };
}

/** Live run events as SSE for the app (open while the app is in the foreground). */
export async function streamRun(ctx: Ctx, runId: string, signal?: AbortSignal): Promise<Response> {
  const { botName } = await runPrimaryBotName(ctx, runId);
  const upstream = await ctx.client.beta.sessions.events.stream(runId, undefined, { signal });
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        // catch up on everything that already happened (stream has no replay), then follow live
        const seen = new Set<string>();
        for (const e of await listRunEvents(ctx, runId)) {
          seen.add(String(e.id));
          const item = normalizeEvent(e, botName);
          if (item) controller.enqueue(enc.encode(`data: ${JSON.stringify(item)}\n\n`));
        }
        for await (const raw of upstream) {
          const e = raw as unknown as Record<string, unknown>;
          if (seen.has(String(e.id))) continue;
          const item = normalizeEvent(e, botName);
          if (item) controller.enqueue(enc.encode(`data: ${JSON.stringify(item)}\n\n`));
          if (item?.kind === "status" && (item.status === "done" || item.status === "failed")) break;
        }
      } catch (err) {
        controller.enqueue(enc.encode(`data: ${JSON.stringify({ id: "error", kind: "status", status: "stream_error", text: String(err) })}\n\n`));
      } finally {
        controller.close();
      }
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache" } });
}

export async function confirmTool(ctx: Ctx, runId: string, toolUseId: string, allow: boolean): Promise<void> {
  await ctx.client.beta.sessions.events.send(runId, {
    events: [{ type: "user.tool_confirmation", tool_use_id: toolUseId, result: allow ? "allow" : "deny" }],
  });
}

export async function replyToRun(ctx: Ctx, runId: string, text: string): Promise<void> {
  if (!text.trim()) bad("text required");
  await ctx.client.beta.sessions.events.send(runId, { events: [{ type: "user.message", content: [{ type: "text", text }] }] });
  await ctx.db.prepare("UPDATE runs SET status = 'running' WHERE id = ?").bind(runId).run();
}

export async function stopRun(ctx: Ctx, runId: string): Promise<void> {
  await ctx.client.beta.sessions.events.send(runId, { events: [{ type: "user.interrupt" }] });
}

// ---------- routines (scheduled deployments) ----------

export interface RoutineInput {
  chatId: string;
  botId?: string;
  name: string;
  cron: string;
  timezone: string;
  prompt: string;
  budgetUsd?: number;
}

const CRON_RE = /^(\S+\s+){4}\S+$/;

export async function createRoutine(ctx: Ctx, r: RoutineInput): Promise<{ id: string; deploymentId: string; upcoming: string[] }> {
  if (!CRON_RE.test(r.cron.trim())) bad("cron must have 5 fields");
  if (!r.prompt?.trim() || !r.name?.trim()) bad("name and prompt required");
  const setup = await sessionSetup(ctx, r.chatId, r.botId);
  const environmentId = await ensureEnvironment(ctx);
  const dep = await ctx.client.beta.deployments.create({
    name: r.name.slice(0, 80),
    agent: setup.agentId,
    environment_id: environmentId,
    resources: setup.resources,
    budget: { type: "limit", max_list_cost: { amount: budgetCents(ctx.env, r.budgetUsd), currency: "USD" } },
    metadata: { forge_chat_id: r.chatId },
    initial_events: [{ type: "user.message", content: [{ type: "text", text: r.prompt.trim() }] }],
    schedule: { type: "cron", expression: r.cron.trim(), timezone: r.timezone || "UTC" },
  });
  const id = newId("rtn");
  await ctx.db
    .prepare("INSERT INTO routines (id, chat_id, bot_id, solo_bot_id, deployment_id, name, cron, timezone, prompt, paused, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)")
    .bind(id, r.chatId, setup.primaryBot.id, r.botId ?? null, dep.id, r.name, r.cron.trim(), r.timezone || "UTC", r.prompt.trim(), nowIso())
    .run();
  const upcoming = ((dep as unknown as { schedule?: { upcoming_runs_at?: string[] } }).schedule?.upcoming_runs_at ?? []).slice(0, 3);
  return { id, deploymentId: dep.id, upcoming };
}

interface RoutineRow {
  id: string;
  chat_id: string;
  bot_id: string | null;
  solo_bot_id: string | null;
  deployment_id: string;
  name: string;
  cron: string;
  timezone: string;
  prompt: string;
  paused: number;
}

export async function getRoutine(ctx: Ctx, id: string): Promise<RoutineRow> {
  const row = await ctx.db.prepare("SELECT * FROM routines WHERE id = ?").bind(id).first<RoutineRow>();
  if (!row) notFound("routine not found");
  return row;
}

export async function setRoutinePaused(ctx: Ctx, id: string, paused: boolean): Promise<void> {
  const row = await getRoutine(ctx, id);
  if (paused) await ctx.client.beta.deployments.pause(row.deployment_id);
  else await ctx.client.beta.deployments.unpause(row.deployment_id);
  await ctx.db.prepare("UPDATE routines SET paused = ? WHERE id = ?").bind(paused ? 1 : 0, id).run();
}

export async function runRoutineNow(ctx: Ctx, id: string): Promise<void> {
  const row = await getRoutine(ctx, id);
  await ctx.client.beta.deployments.run(row.deployment_id);
}

export async function deleteRoutine(ctx: Ctx, id: string): Promise<void> {
  const row = await getRoutine(ctx, id);
  await ctx.client.beta.deployments.archive(row.deployment_id);
  await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(id).run();
}

export async function listRoutines(ctx: Ctx): Promise<RoutineRow[]> {
  return (await ctx.db.prepare("SELECT * FROM routines ORDER BY created_at DESC").all<RoutineRow>()).results;
}

/** Register a session started by a routine so the idle webhook can route its results. */
export async function registerRoutineSession(ctx: Ctx, deploymentRunId: string): Promise<string | null> {
  const run = await ctx.client.beta.deploymentRuns.retrieve(deploymentRunId);
  if (!run.session_id) return null;
  const routine = await ctx.db.prepare("SELECT * FROM routines WHERE deployment_id = ?").bind(run.deployment_id).first<RoutineRow>();
  if (!routine) return null;
  await ctx.db
    .prepare("INSERT OR IGNORE INTO runs (id, chat_id, bot_id, solo_bot_id, kind, status, title, created_at) VALUES (?, ?, ?, ?, 'routine', 'running', ?, ?)")
    .bind(run.session_id, routine.chat_id, routine.bot_id, routine.solo_bot_id, routine.name, run.created_at ?? nowIso())
    .run();
  await addFeed(ctx.db, routine.chat_id, "status", { runId: run.session_id, status: "running", title: `Routine: ${routine.name}` });
  return run.session_id;
}
