import { createSdkMcpServer, tool } from "@anthropic-ai/claude-agent-sdk";
import { z } from "zod";
import { pushAll } from "./apns.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { addFeed, newId } from "./db.ts";
import { HttpError, nowIso } from "./http.ts";
import { type RoutineRow, createRoutine, listRoutines, parseWhen, userTimeZone } from "./routines.ts";
import { reportMetric } from "./goals.ts";
import { WebError, crawlSite, formatCrawl, formatHits, formatPage, readPage, search } from "./websearch.ts";
import { publishSkill, reportProblem } from "./improve.ts";
import type { Source } from "./learning.ts";
import { runNews } from "./lanehub.ts";
import { questionOptions, statusLineOf, updateTask } from "./taskboard.ts";
import { TASK_STAGES, todoForRun } from "./todos.ts";
import { ENTITY_TYPES, FACT_KINDS, MEMORY_TOOL_DOCS, runMemoryTool, viewerOf } from "./facts.ts";
import { COEDIT_TOOL_DOC, runQueueTool } from "./coedit.ts";

/**
 * Forge's own tools for a run, served in-process to Claude Code as the MCP server "forge":
 * a bot can schedule its own follow-ups, see and cancel them, and notify the user's phone.
 */

export interface ForgeToolContext {
  runId: string;
  chatId: string;
  botName: string;
  /** Set for a one-bot run: follow-ups go to the same bot. */
  soloBotId?: string;
  /** The server's web search tools (websearch.ts), when a bot in the run has web search on. */
  web?: boolean;
  /** Whose learning setting decides whether a published skill goes live at once (the run's lead). */
  botId?: string;
  /** Where published skills are said to come from: "practice" in a practice session. */
  source?: Source;
}

/** Forge's web tools as run tool names, for disallowing them per bot. */
export const WEB_TOOL_NAMES = ["mcp__forge__web_search", "mcp__forge__read_page", "mcp__forge__crawl_site"];

const text = (t: string, isError = false) => ({ content: [{ type: "text" as const, text: t }], ...(isError ? { isError: true } : {}) });
const fail = (e: unknown) => text(e instanceof HttpError ? e.message : `Failed: ${String((e as Error)?.message ?? e)}`, true);

export const NOTIFY_PER_HOUR = 6;

function describe(r: RoutineRow & { upcoming: string[] }): string {
  const when = r.run_at ? `once at ${r.run_at}` : `cron "${r.cron}" (${r.timezone})`;
  const next = r.upcoming[0] ? `, next ${r.upcoming[0]}` : r.paused ? ", paused" : "";
  return `- ${r.id}: "${r.name}" ${when}${next}, made by ${r.created_by === "agent" ? "a bot" : r.created_by === "user" ? "the user" : r.created_by}`;
}

export function forgeServer(ctx: Ctx, f: ForgeToolContext) {
  return createSdkMcpServer({
    name: "forge",
    version: "1.0.0",
    instructions: "Forge: schedule your own follow-ups, notify the user, publish a skill you built, and report a problem with your task or environment.",
    tools: forgeTools(ctx, f),
  });
}

export function forgeTools(ctx: Ctx, f: ForgeToolContext) {
  return [
      ...memoryTools(ctx, f),
      ...(ctx.env.DESK_URL ? [queueTool(ctx, f)] : []),
      tool(
        "schedule",
        "Schedule a follow-up run for yourself in this chat: a one-off (\"in 45 minutes\", \"in 2 hours\", or an ISO time) or recurring (a 5-field cron line in the user's time zone). " +
          "The follow-up starts with `prompt` as its task and, unless fresh is true, continues this conversation so you remember the context. " +
          "Use it to keep promises over time (\"check the deploy in an hour\"), not for busywork. Limits: 10 bot-made schedules per chat, recurring ones at least 15 minutes apart.",
        {
          when: z.string().describe('"in 30 minutes", "in 3 hours", "in 2 days", an ISO 8601 time, or a cron line like "0 9 * * 1-5"'),
          prompt: z.string().describe("What to do then, written so you'll understand it later"),
          title: z.string().describe("A short name the user sees"),
          fresh: z.boolean().optional().describe("Start a new conversation instead of continuing this one"),
          timezone: z.string().optional().describe("IANA time zone for a cron line; defaults to the user's"),
        },
        async (args) => {
          try {
            const tz = args.timezone || (await userTimeZone(ctx));
            const when = parseWhen(args.when);
            const { id, upcoming } = await createRoutine(
              ctx,
              { chatId: f.chatId, botId: f.soloBotId, name: args.title, prompt: args.prompt, timezone: tz, cron: when.cron, runAt: when.runAt, continueThread: !args.fresh },
              { createdBy: "agent", sourceRunId: f.runId },
            );
            await audit(ctx.db, { actor: `bot:${f.botName}`, action: "schedule.create", target: id, detail: { chat: f.chatId, when: args.when, title: args.title }, runId: f.runId });
            return text(`Scheduled ${id} "${args.title}". Next: ${upcoming.join(", ") || "none"}. (Now: ${nowIso()})`);
          } catch (e) {
            return fail(e);
          }
        },
      ),
      tool("list_schedules", "List this chat's schedules: yours, the user's and the heartbeat.", {}, async () => {
        const rows = await listRoutines(ctx, f.chatId);
        return text(rows.length ? `Now: ${nowIso()}\n${rows.map(describe).join("\n")}` : `No schedules in this chat. (Now: ${nowIso()})`);
      }),
      tool(
        "cancel_schedule",
        "Cancel a schedule a bot made in this chat (by id from list_schedules). You can't cancel the user's own schedules or the heartbeat.",
        { id: z.string() },
        async ({ id }) => {
          const row = await ctx.db.prepare("SELECT * FROM routines WHERE id = ?").bind(id).first<RoutineRow>();
          if (!row || row.chat_id !== f.chatId) return text(`No schedule ${id} in this chat.`, true);
          if (row.created_by !== "agent") return text("That schedule belongs to the user: ask them to change it.", true);
          await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(id).run();
          await audit(ctx.db, { actor: `bot:${f.botName}`, action: "schedule.cancel", target: id, detail: { chat: f.chatId }, runId: f.runId });
          return text(`Cancelled ${id}.`);
        },
      ),
      tool(
        "report_metric",
        "Record a measurement of one of this chat's standing goals (ids are in your instructions). Measure it from a real source first; the evidence (how you measured it and what it showed) is required and shown to the user.",
        {
          goal_id: z.string(),
          value: z.number(),
          evidence: z.string().describe("the command, query or source, and what it showed"),
        },
        async (args) => {
          try {
            return text(await reportMetric(ctx, { goalId: args.goal_id, chatId: f.chatId, value: args.value, evidence: args.evidence, runId: f.runId, bot: f.botName }));
          } catch (e) {
            return fail(e);
          }
        },
      ),
      tool(
        "notify",
        "Send the user a push notification now. Only for things they'd want to know right away (something broke, a decision is needed, a long task finished early). At most 6 an hour per chat.",
        { title: z.string(), body: z.string() },
        async ({ title, body }) => {
          const since = new Date(Date.now() - 3_600_000).toISOString();
          const n = await ctx.db.prepare("SELECT COUNT(*) AS n FROM audit WHERE action = 'notify' AND target = ? AND at > ?").bind(f.chatId, since).first<{ n: number }>();
          if ((n?.n ?? 0) >= NOTIFY_PER_HOUR) return text(`Not sent: already ${NOTIFY_PER_HOUR} notifications this hour. Put it in your report instead.`, true);
          await audit(ctx.db, { actor: `bot:${f.botName}`, action: "notify", target: f.chatId, detail: { title }, runId: f.runId });
          await addFeed(ctx.db, f.chatId, "notice", { id: newId("ntf"), runId: f.runId, bot: f.botName, title, body, text: `${f.botName}: ${title}${body ? `\n${body}` : ""}`.slice(0, 1000), at: nowIso() });
          const sent = await pushAll(ctx.env, ctx.db, { title: `${f.botName}: ${title}`.slice(0, 100), body: body.slice(0, 240) || title, chatId: f.chatId, runId: f.runId }).catch(() => 0);
          return text(sent ? "Sent." : "Shown in the app (push isn't set up on this server).");
        },
      ),
      ...taskTools(ctx, f),
      tool(
        "publish_skill",
        "Publish a skill you built in /workspace/.forge/skills/<name>/ (SKILL.md, plus any scripts, reference files and an mcp.json tool server) to the team's skills library. " +
          "The folder is checked for real first: its tool server is started and asked for its tools, and check.sh is run if there is one. A refusal says what to fix; fix it and publish again. " +
          "To change an existing skill, copy its folder there first and publish under the same name.",
        {
          name: z.string().describe("the folder name under /workspace/.forge/skills/"),
          reason: z.string().describe("what it is for and what showed it is needed (the user reads this)"),
        },
        async (args) => {
          try {
            const r = await publishSkill(ctx, { chatId: f.chatId, name: args.name, reason: args.reason, botId: f.botId, runId: f.runId, source: f.source });
            return text(r.text, !r.ok);
          } catch (e) {
            return fail(e);
          }
        },
      ),
      tool(
        "report_problem",
        "Report something wrong with your task or environment that you can't fix yourself: a tool that fails or returns nothing, a credential that doesn't work, a missing file or permission, instructions that contradict each other. " +
          "The user sees it and the setup gets fixed. Then carry on as best you can.",
        {
          what: z.string().describe("one line: what is wrong"),
          details: z.string().optional().describe("what you tried and what happened (the exact error, the command)"),
        },
        async (args) => {
          try {
            return text(await reportProblem(ctx, { chatId: f.chatId, runId: f.runId, bot: f.botName, what: args.what, details: args.details }));
          } catch (e) {
            return fail(e);
          }
        },
      ),
      ...(f.web ? webTools(ctx) : []),
  ];
}

function webTools(ctx: Ctx) {
  const guard = async (fn: () => Promise<string>) => {
    try {
      return text(await fn());
    } catch (e) {
      return e instanceof WebError ? text(e.message, true) : fail(e);
    }
  };
  return [
    tool(
      "web_search",
      "Search the web (several search engines at once). Returns up to 10 results with title, URL and snippet. Read promising results with read_page before relying on them.",
      { query: z.string().describe("what to look for; plain words work best"), time_range: z.enum(["any", "day", "week", "month", "year"]).optional().describe("only results from this period") },
      async (a) => guard(async () => formatHits(a.query, await search(ctx.env, { query: a.query, timeRange: a.time_range === "any" ? undefined : a.time_range }))),
    ),
    tool(
      "read_page",
      "Read one web page as clean markdown (articles, docs, product pages; JavaScript-heavy pages work too). Public http(s) URLs only.",
      { url: z.string().describe("the full URL") },
      async (a) => guard(async () => formatPage(await readPage(ctx.env, a.url))),
    ),
    tool(
      "crawl_site",
      "Read several pages of one site at once, following its links (same site only). Each page is shortened; use read_page for the full text of one page.",
      { url: z.string().describe("where to start"), max_pages: z.number().int().min(1).max(20).optional().describe("how many pages, 1-20 (default 10)") },
      async (a) => guard(async () => formatCrawl(await crawlSite(ctx.env, { url: a.url, maxPages: a.max_pages }))),
    ),
  ];
}

/** The line in a run's instructions that tells the bot about these tools. */
export function automationNote(): string {
  return `Forge tools (mcp__forge__*): schedule a follow-up for yourself (one-off or recurring), list or cancel your schedules, report a goal's metric, notify the user's phone, publish a skill you built (publish_skill), report a problem with your task or environment (report_problem), and, where web search is on, search the web (web_search), read a page (read_page) or several pages of a site (crawl_site). When you promise to check on something later, schedule it rather than waiting. The time now is ${nowIso()} (UTC).`;
}

/**
 * The task board, for a run that works a task (taskboard.ts): read its body, keep it current, post milestones.
 * The task is the one this run was started for; a run without one is told so.
 */
export function taskTools(ctx: Ctx, f: ForgeToolContext) {
  const mine = async () => {
    const t = await todoForRun(ctx, f.runId);
    if (!t || t.body === null) throw new HttpError(404, "This run is not working a task on the board. Report in your final message instead.");
    return t;
  };
  const post = (entry: Parameters<typeof runNews>[2]) => runNews(ctx, f.chatId, entry);
  return [
    tool("task_get", "Your task's number, title, stage and whole body: the state to resume from.", {}, async () => {
      try {
        const t = await mine();
        return text(`#${t.n} ${t.title} [${t.stage}]\n\n${t.body}`);
      } catch (e) {
        return fail(e);
      }
    }),
    tool(
      "task_update",
      "Keep your task's body current, so anyone can resume it from the body alone: line 1 a one-line status the human sees, then goal, plan, decisions, findings and next steps. " +
        "stage: done once the result is posted to the chat; for_review with a question, 2 to 4 options and the recommended one when only the human can decide (then finish); queued with wake when it waits on an outside event (then finish).",
      {
        body: z.string().optional().describe("the whole new body; line 1 is the status"),
        status_line: z.string().optional().describe("a new line 1 only"),
        note: z.string().optional().describe("one line to add at the end of the body"),
        stage: z.enum(TASK_STAGES as [string, ...string[]]).optional(),
        wake: z.string().optional().describe("stage queued: what outside event will wake it"),
        question: z.string().optional().describe("stage for_review: the question, one sentence"),
        options: z.array(z.string()).optional().describe("stage for_review: 2 to 4 answers"),
        recommended: z.number().optional().describe("stage for_review: the number of the recommended option, from 1"),
      },
      async (a) => {
        try {
          const t = await mine();
          const stage = a.stage as (typeof TASK_STAGES)[number] | undefined;
          const question = stage === "for_review" ? { question: (a.question ?? "").trim(), options: (a.options ?? []).map((o) => o.trim()).filter(Boolean), recommended: (a.recommended ?? 0) - 1 } : undefined;
          const after = await updateTask(ctx, f.chatId, t.n, { body: a.body, statusLine: a.status_line, note: a.note, stage, wake: stage === "queued" ? (a.wake ?? "") : undefined, question }, "bot", `bot:${f.botName}`);
          await audit(ctx.db, { actor: `bot:${f.botName}`, action: "task.update", target: `${f.chatId}#${t.n}`, detail: { stage: after.stage }, runId: f.runId });
          if (after.stage === "for_review" && after.question) {
            const botId = f.soloBotId ?? f.botId;
            const q = `#${after.n} ${after.title}: ${after.question.question}`.slice(0, 300);
            await post(
              botId
                ? { id: newId("ask"), kind: "bot", botId, runId: f.runId, text: q, ask: { question: q, options: questionOptions(after.question), other: true }, at: nowIso() }
                : { id: newId("ask"), kind: "note", runId: f.runId, text: `❓ ${q}\n${questionOptions(after.question).map((o, i) => `${i + 1}. ${o}`).join("\n")}`, at: nowIso() },
            );
            await pushAll(ctx.env, ctx.db, { title: `${f.botName}: a decision is needed`, body: q.slice(0, 240), chatId: f.chatId, runId: f.runId }).catch(() => 0);
            return text("Asked in the team chat with the options as buttons; the task waits in for_review. Finish now with a short report: the answer restarts it.");
          }
          return text(`#${after.n} is ${after.stage}: ${statusLineOf(after.body ?? "-")}` + (after.stage === "queued" || after.stage === "done" ? ". Finish now with a short report." : ""));
        } catch (e) {
          return fail(e);
        }
      },
    ),
    tool(
      "task_post",
      "Post a milestone or the result of your task to the team chat: what was reached, found or made, in a few lines. Not a narration of each step: at most a handful per task.",
      { text: z.string().describe("the milestone or result, a few lines") },
      async (a) => {
        try {
          const t = await mine();
          const body = a.text.trim().slice(0, 3000);
          if (!body) return text("Nothing to post.", true);
          const since = new Date(Date.now() - 3_600_000).toISOString();
          const n = await ctx.db.prepare("SELECT COUNT(*) AS n FROM audit WHERE action = 'task.post' AND target = ? AND at > ?").bind(`${f.chatId}#${t.n}`, since).first<{ n: number }>();
          if ((n?.n ?? 0) >= 8) return text("Not posted: 8 updates this hour already. Keep the rest for your report.", true);
          await audit(ctx.db, { actor: `bot:${f.botName}`, action: "task.post", target: `${f.chatId}#${t.n}`, runId: f.runId });
          await post({ id: newId("tpost"), kind: "note", botId: f.soloBotId ?? f.botId, runId: f.runId, text: `📌 #${t.n} ${t.title}: ${body}`, report: body, at: nowIso() });
          return text("Posted to the team chat.");
        } catch (e) {
          return fail(e);
        }
      },
    ),
  ];
}

/** Typed durable memory (facts.ts): the same three tools the chat lane has. */
function memoryTools(ctx: Ctx, f: ForgeToolContext) {
  const viewer = () => viewerOf(f.chatId, f.soloBotId ?? f.botId);
  const run = async (name: string, a: Record<string, unknown>) => {
    const out = await runMemoryTool(ctx, viewer(), name, a, `bot:${f.soloBotId ?? f.botId ?? f.botName}`);
    return text(out.text, !!out.isError);
  };
  return [
    tool("memory_recall", MEMORY_TOOL_DOCS.memory_recall, { query: z.string(), kind: z.enum(["any", ...FACT_KINDS]).optional() }, (a) => run("memory_recall", a)),
    tool(
      "memory_write",
      MEMORY_TOOL_DOCS.memory_write,
      {
        kind: z.enum(FACT_KINDS),
        scope: z.enum(["user", "team", "bot"]).optional(),
        text: z.string(),
        subject: z.string().optional(),
        entity_type: z.enum(ENTITY_TYPES).optional(),
        date: z.string().optional().describe("YYYY-MM-DD"),
        id: z.string().optional().describe("a fact to replace"),
      },
      (a) => run("memory_write", a),
    ),
    tool("memory_forget", MEMORY_TOOL_DOCS.memory_forget, { id: z.string() }, (a) => run("memory_forget", a)),
  ];
}

/** A change to a file that may be open in the live editor (coedit.ts): queued while it is open. */
function queueTool(ctx: Ctx, f: ForgeToolContext) {
  return tool(
    "office_queue_edit",
    COEDIT_TOOL_DOC,
    {
      path: z.string().describe("from the shared folder's root, like /Finance/budget.xlsx"),
      op: z.enum(["xlsx_edit", "write_text"]),
      edits: z.array(z.object({ sheet: z.string(), cell: z.string(), value: z.union([z.string(), z.number(), z.boolean(), z.null()]), prior: z.union([z.string(), z.number(), z.boolean(), z.null()]).optional() })).optional(),
      content: z.string().optional(),
      base_etag: z.string().optional(),
    },
    async (a) => {
      const out = await runQueueTool(ctx, { chatId: f.chatId, botId: f.soloBotId ?? f.botId, author: `bot:${f.botName}` }, a);
      return text(out.text, !!out.isError);
    },
  );
}
