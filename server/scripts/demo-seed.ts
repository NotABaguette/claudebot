#!/usr/bin/env node
/**
 * Demo seeder: fills a FRESH local Forge server with realistic, varied content so every screen of the apps has
 * something to show (screenshots, design passes). Never point it at a real server: it writes straight into the
 * data dir's database for what has no write route.
 *
 *   FORGE_URL=http://127.0.0.1:8899 APP_TOKEN=… FORGE_DATA_DIR=/tmp/forge-demo \
 *     node --experimental-strip-types scripts/demo-seed.ts
 *
 * Usually started by scripts/demo-server.sh, which makes the temp data dir and starts the server first.
 *
 * What goes through the server's own HTTP routes: bots, chats (with a team layout), todos, schedules, heartbeat,
 * a trigger, goals, memory files, remembered notes and proposed skills (learning entries, pending and applied),
 * rules, spend caps, Auto review, files on the team machine. What has no write route is written into the same
 * database the way the server writes it: thread entries (lane_entries, LaneEntry JSON as chatlane.ts keeps it),
 * background runs and their events (runs, run_events), a loop (loops), pending approvals, goal history
 * (goal_values), Library pages (pages), trigger deliveries, spend rows and an MCP connection.
 */
import { join } from "node:path";
import { openDb } from "../src/db.ts";
import type { LaneEntry, Turn } from "../src/chatlane.ts";
import type { FeedItem } from "../src/agents.ts";
import { MODES, type Mode } from "../src/models.ts";

const BASE = (process.env.FORGE_URL ?? "").replace(/\/+$/, "");
const TOKEN = process.env.APP_TOKEN ?? "";
const DATA_DIR = process.env.FORGE_DATA_DIR ?? "";
if (!BASE || !TOKEN || !DATA_DIR) {
  console.error("set FORGE_URL, APP_TOKEN and FORGE_DATA_DIR (see scripts/demo-server.sh)");
  process.exit(2);
}
if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(BASE)) {
  console.error(`refusing to seed ${BASE}: the demo seeder only writes to a local server`);
  process.exit(2);
}

const db = openDb(join(DATA_DIR, "forge.db"));
const TZ = "Europe/London";

// ---------- helpers ----------

async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: { authorization: `Bearer ${TOKEN}`, ...(body === undefined ? {} : { "content-type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(15_000),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${path} → ${res.status}: ${text.slice(0, 300)}`);
  return (text ? JSON.parse(text) : null) as T;
}

const NOW = Date.now();
/** An ISO time `min` minutes ago. */
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();
let idn = 0;
const hex = (n: number) => Array.from(globalThis.crypto.getRandomValues(new Uint8Array(n)), (b) => b.toString(16).padStart(2, "0")).join("");
const id = (prefix: string) => `${prefix}_${hex(12)}`;
const toolId = () => `toolu_demo${String(++idn).padStart(4, "0")}${hex(6)}`;

async function sql(q: string, ...args: unknown[]) {
  await db.prepare(q).bind(...args).run();
}

// ---------- bots ----------

type DemoBot = { id: string; name: string; emoji: string; role: string; instructions: string; mode: Mode; webSearch?: boolean; machine?: string; learning?: { memory?: string; skills?: string } };

const nova: DemoBot = {
  id: "bot_demo_nova",
  name: "Nova",
  emoji: "🧭",
  role: "Product lead: keeps the launch on track and splits the work",
  instructions: "Lead the team. Keep plan.md current, hand work to the right teammate, and give the user short, honest status updates.",
  mode: "deep",
  learning: { memory: "auto", skills: "ask" },
};
const byte: DemoBot = {
  id: "bot_demo_byte",
  name: "Byte",
  emoji: "🛠️",
  role: "Full-stack engineer: builds, tests and ships",
  instructions: "Work in /workspace/repo. Run the tests before you say something works. Small commits, clear messages.",
  mode: "build",
  machine: "askRisky",
  learning: { memory: "ask", skills: "auto" },
};
const pixel: DemoBot = {
  id: "bot_demo_pixel",
  name: "Pixel",
  emoji: "🎨",
  role: "Product designer: flows, UI and copy",
  instructions: "Sketch options before polishing one. Explain the trade-offs in a sentence each.",
  mode: "build",
  webSearch: false,
  learning: { memory: "auto", skills: "ask" },
};
const scout: DemoBot = {
  id: "bot_demo_scout",
  name: "Scout",
  emoji: "🔎",
  role: "Researcher: markets, competitors and sources",
  instructions: "Cite every claim with a link. Prefer primary sources and say how fresh they are.",
  mode: "fast",
  learning: { memory: "ask", skills: "ask" },
};
const ledger: DemoBot = {
  id: "bot_demo_ledger",
  name: "Ledger",
  emoji: "📊",
  role: "Growth analyst: metrics, funnels and experiments",
  instructions: "Show the query or script behind every number. Flag anything that looks like noise.",
  mode: "build",
  machine: "askAlways",
  learning: { memory: "auto", skills: "auto" },
};
const quill: DemoBot = {
  id: "bot_demo_quill",
  name: "Quill",
  emoji: "✍️",
  role: "Writer: posts, emails and docs in your voice",
  instructions: "Short sentences. No buzzwords. Offer two headline options when it matters.",
  mode: "fast",
  webSearch: false,
  machine: "off",
  learning: { memory: "auto", skills: "ask" },
};
const BOTS = [nova, byte, pixel, scout, ledger, quill];

// ---------- chats ----------

const launch = {
  id: "chat_demo_launch",
  title: "Tidepool launch crew",
  botIds: [nova.id, byte.id, pixel.id, scout.id],
  leadId: nova.id,
  goal: "Ship the Tidepool public beta by March 14 with 500 signups in the first week",
  talk: "all",
  layout: {
    shape: "lead_and_specialists",
    shapeName: "Lead and specialists",
    why: "One lead keeps the plan and the user informed; each specialist owns a clear slice of the launch, so work runs in parallel without stepping on each other.",
    flow: [
      { who: "Nova", does: "Turns your request into tasks and hands each to the right teammate", then: "Byte, Pixel or Scout" },
      { who: "Byte", does: "Builds and tests in the team machine, opens a pull request", then: "Nova reviews and reports back" },
      { who: "Pixel", does: "Sketches two or three directions, then polishes the one you pick", then: "Byte implements it" },
      { who: "Scout", does: "Researches competitors and sources, writes findings to memory", then: "Nova folds it into the plan" },
    ],
    checks: [
      { what: "Tests pass before anything is called done", by: "Byte", when: "Every change" },
      { what: "The plan matches what was actually shipped", by: "Nova", when: "Every Friday" },
    ],
    state: [
      { path: "plan.md", purpose: "The launch plan: milestones, owners, dates", owner: "Nova", startsAs: "# Launch plan\n" },
      { path: "findings.md", purpose: "Research with sources", owner: "Scout", startsAs: "# Findings\n" },
    ],
    heartbeat: "4h",
    heartbeatWhy: "Catch failing checks and stale tasks while you're away.",
    schedules: [{ title: "Monday launch review", cron: "0 9 * * 1", task: "Review the launch plan against last week's progress and post a short status." }],
    risks: [
      { risk: "Force-pushes or deploys without review", guard: "Risky commands ask you first" },
      { risk: "Research going stale", guard: "Scout dates every source in findings.md" },
    ],
    alternatives: [{ option: "One generalist bot", tradeoff: "Cheaper, but research and engineering would queue behind each other." }],
    cost: "moderate",
    costWhy: "Four bots, mostly in Build mode; the lead uses Deep mode for planning.",
  },
};
const growth = {
  id: "chat_demo_growth",
  title: "Growth lab",
  botIds: [ledger.id, scout.id],
  leadId: ledger.id,
  goal: "Grow weekly active teams 20% this quarter",
};
const desk = { id: "chat_demo_desk", title: "Writing desk", botIds: [quill.id] };

// ---------- thread entries, as chatlane.ts writes them ----------

type Step =
  | { tool: "bash"; command: string; output: string; exit: number }
  | { tool: "web_search"; query: string; results: string }
  | { tool: "read_page"; url: string; text: string }
  | { tool: "write_file"; path: string; content: string }
  | { tool: "memory" | "save_page" | "todo" | "start_background_task" | "handoff" | "ask_user"; input: Record<string, unknown>; result: string };

/** A bot's turn the way the lane keeps it: the exact assistant messages, tool calls and results, then the reply. */
function botTurn(bot: DemoBot, steps: Step[], reply: string, o: { lead?: string; ask?: Turn["ask"] } = {}): Turn {
  const messages: Turn["messages"] = [];
  const lead = o.lead ?? "";
  steps.forEach((s, i) => {
    const tid = toolId();
    const name = s.tool;
    const input =
      s.tool === "bash" ? { command: s.command } : s.tool === "web_search" ? { query: s.query } : s.tool === "read_page" ? { url: s.url } : s.tool === "write_file" ? { path: s.path, content: s.content } : s.input;
    const result =
      s.tool === "bash" ? `Exit code ${s.exit}.\n${s.output}` : s.tool === "web_search" ? s.results : s.tool === "read_page" ? s.text : s.tool === "write_file" ? `Wrote ${s.content.length} bytes to ${s.path}.` : s.result;
    const content: unknown[] = [];
    if (i === 0 && lead) content.push({ type: "text", text: lead });
    content.push({ type: "tool_use", id: tid, name, input });
    messages.push({ role: "assistant", content });
    messages.push({ role: "user", content: [{ type: "tool_result", tool_use_id: tid, content: result, ...(s.tool === "bash" && s.exit !== 0 ? { is_error: true } : {}) }] });
  });
  const last: unknown[] = [{ type: "text", text: reply }];
  if (o.ask) {
    const tid = toolId();
    last.push({ type: "tool_use", id: tid, name: "ask_user", input: o.ask });
  }
  messages.push({ role: "assistant", content: last });
  const out = 180 + Math.round(reply.length / 3.5) + steps.length * 60;
  return { context: [], messages, model: MODES[bot.mode].model, inputTokens: 4200 + steps.length * 900, outputTokens: out, skillsUsed: [], stopReason: o.ask ? "tool_use" : "end_turn", ...(o.ask ? { ask: o.ask } : {}) };
}

const user = (text: string, at: string): LaneEntry => ({ id: `web-demo${hex(6)}`, kind: "user", text, at });
const bot = (b: DemoBot, text: string, at: string, steps: Step[] = [], o: { lead?: string; ask?: Turn["ask"] } = {}): LaneEntry => {
  const turn = botTurn(b, steps, text, o);
  return { id: id("ent"), kind: "bot", botId: b.id, text: (o.lead ? `${o.lead}\n\n` : "") + text, turn, at, ...(o.ask ? { ask: o.ask } : {}) };
};

async function thread(chatId: string, entries: LaneEntry[]) {
  let seq = 0;
  for (const e of entries) {
    seq += 1;
    await sql("INSERT INTO lane_entries (chat_id, seq, id, json) VALUES (?, ?, ?, ?)", chatId, seq, e.id, JSON.stringify(e));
  }
}

// ---------- runs, as agents.ts writes them ----------

async function run(r: { id: string; chatId: string; botId: string; kind: string; status: string; title: string; cost: number; created: number; finished?: number; startedBy?: string | null; triggerId?: string; outcome?: unknown }, items: Omit<FeedItem, "id">[]) {
  const input = { prompt: r.title, deliverable: false, budget: 5 };
  await sql(
    "INSERT INTO runs (id, chat_id, bot_id, solo_bot_id, kind, status, title, session_id, cost_usd, created_at, finished_at, priority, attempts, input, trigger_id, started_by, outcome) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
    r.id, r.chatId, r.botId, r.kind, r.status, r.title, `sess-${hex(8)}`, r.cost, ago(r.created), r.finished === undefined ? null : ago(r.finished),
    r.kind === "run" ? 0 : 2, JSON.stringify(input), r.triggerId ?? null, r.startedBy ?? null, r.outcome ? JSON.stringify(r.outcome) : null,
  );
  let seq = 0;
  for (const it of items) {
    seq += 1;
    await sql("INSERT INTO run_events (run_id, seq, json) VALUES (?, ?, ?)", r.id, seq, JSON.stringify({ id: `${r.id}-${seq}`, ...it }));
  }
}

// =====================================================================================================

async function main() {
  const health = await api("GET", "/health");
  if (!health.ok) throw new Error("server is not healthy");
  if ((await api<unknown[]>("GET", "/chats")).length) throw new Error("this server already has chats: the demo seeder only fills a fresh one");

  // ---- bots and chats (the app's editors do exactly this) ----
  for (const b of BOTS) await api("PUT", `/bots/${b.id}`, b);
  for (const c of [desk, growth, launch]) await api("PUT", `/chats/${c.id}`, c);

  // ---- background runs ----
  const runE2E = id("run");
  const runDeploy = id("run");
  const runPricing = id("run");
  const runDigest = id("run");
  const runImport = id("run");
  const runCopy = id("run");
  const loopId = id("loop");

  await run({ id: runPricing, chatId: launch.id, botId: nova.id, kind: "run", status: "done", title: "Competitor pricing deep-dive: team plans of the top 5 note apps", cost: 0.84, created: 190, finished: 172, startedBy: scout.id, outcome: { result: "good", source: "user", at: ago(150) } }, [
    { kind: "status", status: "running", at: ago(190) },
    { kind: "message", bot: "Scout", text: "Starting with the five apps people compare us to most: Notion, Craft, Obsidian Sync, Bear and Mem.", at: ago(189) },
    { kind: "activity", bot: "Scout", text: "WebSearch: notion team plan price per seat 2026", at: ago(188) },
    { kind: "activity", bot: "Scout", text: "WebFetch: https://www.notion.com/pricing", at: ago(187) },
    { kind: "activity", bot: "Scout", text: "WebSearch: craft docs team pricing", at: ago(185) },
    { kind: "activity", bot: "Scout", text: "WebFetch: https://www.craft.do/pricing", at: ago(184) },
    { kind: "activity", bot: "Scout", status: "error", text: "failed: WebFetch: https://mem.ai/pricing → 403 Forbidden", at: ago(182) },
    { kind: "activity", bot: "Scout", text: "WebSearch: mem.ai teams plan price", at: ago(181) },
    { kind: "activity", bot: "Scout", text: "Write: /workspace/research/pricing.md", at: ago(176) },
    {
      kind: "message",
      bot: "Scout",
      text: "STATUS: done\n\n## Team plans at a glance\n\n| App | Per seat / month | Free tier | Notes |\n|---|---|---|---|\n| Notion | $10 | Yes | AI is an add-on |\n| Craft | $8 | Yes | Strong on docs, weak on tasks |\n| Bear | $3 | Yes | No real team plan |\n| Mem | $12 | No | AI-first, small teams |\n\n**Takeaway:** $8 per seat with a generous free tier puts us in the middle of the pack; nobody bundles shared AI credits yet, which is our opening.\n\nFull notes with sources are in `research/pricing.md`.",
      at: ago(173),
    },
    { kind: "status", status: "done", at: ago(172) },
  ]);

  await run({ id: runE2E, chatId: launch.id, botId: nova.id, kind: "run", status: "running", title: "Run the checkout e2e suite 5× and fix what flakes", cost: 0.37, created: 230, startedBy: byte.id }, [
    { kind: "status", status: "running", at: ago(230) },
    { kind: "message", bot: "Byte", text: "Running the checkout specs five times in a row to see which ones flake, then I'll fix them one by one.", at: ago(229) },
    { kind: "activity", bot: "Byte", text: "Bash: cd /workspace/repo && npm ci", at: ago(228) },
    { kind: "activity", bot: "Byte", text: "Bash: npx playwright test tests/e2e/checkout --repeat-each 5 --reporter line", at: ago(225) },
    { kind: "activity", bot: "Byte", status: "error", text: "failed: Bash: npx playwright test tests/e2e/checkout --repeat-each 5 → 3 failed, 42 passed (checkout-coupon.spec.ts:41 timed out waiting for #order-total)", at: ago(214) },
    { kind: "handoff", bot: "Byte", to: "Pixel", text: "The coupon field moves the order total during its animation. Can the total stay put while the discount row slides in?", at: ago(212) },
    { kind: "message", bot: "Pixel", text: "Yes: reserve the discount row's height up front and fade it in. No layout shift, and the test can wait on the text instead of the position.", at: ago(205) },
    { kind: "activity", bot: "Byte", text: "Edit: /workspace/repo/src/checkout/Summary.tsx", at: ago(150) },
    { kind: "activity", bot: "Byte", text: "Edit: /workspace/repo/tests/e2e/checkout/checkout-coupon.spec.ts", at: ago(140) },
    { kind: "activity", bot: "Byte", text: "Bash: npx playwright test tests/e2e/checkout --repeat-each 5 --reporter line", at: ago(120) },
    { kind: "message", bot: "Byte", text: "45 of 45 passed on the last round. Running the whole suite once more before I open the pull request.", at: ago(9) },
    { kind: "activity", bot: "Byte", text: "Bash: npm run test:e2e", at: ago(8) },
  ]);

  const deployApproval = id("apr");
  await run({ id: runDeploy, chatId: launch.id, botId: nova.id, kind: "run", status: "waiting", title: "Deploy the new pricing page to staging", cost: 0.21, created: 14 }, [
    { kind: "status", status: "running", at: ago(14) },
    { kind: "message", bot: "Nova", text: "Byte will build and push; I'll check the page on staging when it's up.", at: ago(14) },
    { kind: "handoff", bot: "Nova", to: "Byte", text: "Build the pricing page branch and deploy it to staging. Run the smoke tests after.", at: ago(13) },
    { kind: "activity", bot: "Byte", text: "Bash: npm run build", at: ago(12) },
    { kind: "activity", bot: "Byte", text: "Bash: npm run test:smoke", at: ago(9) },
    { kind: "approval", bot: "Byte", toolUseId: deployApproval, text: "deploys to a shared environment: ./scripts/deploy.sh staging --migrate", at: ago(6) },
  ]);

  await run({ id: runDigest, chatId: growth.id, botId: ledger.id, kind: "routine", status: "done", title: "Morning metrics digest", cost: 0.12, created: 300, finished: 296 }, [
    { kind: "status", status: "running", at: ago(300) },
    { kind: "activity", bot: "Ledger", text: "Bash: python scripts/wau.py --weeks 8 --format md", at: ago(299) },
    { kind: "message", bot: "Ledger", text: "Weekly active teams: **1,284** (+6.1% week over week). Activation held at 41%. Nothing unusual in the funnel.", at: ago(297) },
    { kind: "status", status: "done", at: ago(296) },
  ]);

  await run({ id: runImport, chatId: growth.id, botId: ledger.id, kind: "run", status: "failed", title: "Import last month's analytics export into the warehouse", cost: 0.09, created: 520, finished: 512 }, [
    { kind: "status", status: "running", at: ago(520) },
    { kind: "activity", bot: "Ledger", text: "Bash: ls -la /workspace/exports", at: ago(519) },
    { kind: "activity", bot: "Ledger", text: "Bash: python scripts/import_events.py exports/events-2026-11.csv", at: ago(517) },
    { kind: "activity", bot: "Ledger", status: "error", text: "failed: Bash: python scripts/import_events.py → psycopg.OperationalError: connection to warehouse refused", at: ago(514) },
    { kind: "status", status: "failed", text: "The warehouse refused the connection: WAREHOUSE_URL isn't set for this team. Add it as a secret in Settings → Secrets and run this again.", at: ago(512) },
  ]);

  await run({ id: runCopy, chatId: desk.id, botId: quill.id, kind: "run", status: "done", title: "Draft three launch-day tweets", cost: 0.03, created: 1500, finished: 1498 }, [
    { kind: "status", status: "running", at: ago(1500) },
    { kind: "message", bot: "Quill", text: "1. Tidepool is open. Notes, tasks and your team's AI in one calm place.\n2. We built the notes app we wanted at work. Today it's yours.\n3. Beta's live. Bring your team; the first month is on us.", at: ago(1499) },
    { kind: "status", status: "done", at: ago(1498) },
  ]);

  // a loop: Master plans, workers work, until the checklist is done
  await sql("INSERT INTO runs (id, chat_id, bot_id, solo_bot_id, kind, status, title, cost_usd, created_at, priority, attempts) VALUES (?, ?, ?, NULL, 'loop', 'running', ?, ?, ?, 0, 0)", loopId, launch.id, nova.id, "Get the onboarding checklist to 100% done", 1.92, ago(95));
  const checklist = [
    { item: "Welcome email sends within a minute of signup", done: true, evidence: "Byte: e2e test signup-email.spec.ts passes 10/10" },
    { item: "Empty states explain the next step on every screen", done: true, evidence: "Pixel: 7 screens updated, screenshots in /workspace/design/empty" },
    { item: "Import from Notion works for a 500-page workspace", done: false, evidence: "" },
    { item: "Invite flow sends a working link on iOS and web", done: false, evidence: "Byte: works on web; iOS deep link still opens Safari" },
  ];
  const history = [
    { n: 1, assessment: "Email and empty states are done. Import times out on big workspaces.", results: [{ bot: "Byte", status: "done", report: "Welcome email queued on signup; test added." }, { bot: "Pixel", status: "done", report: "Empty states rewritten for 7 screens." }] },
  ];
  const next = { assign: "Byte", directions: [{ bot: "Byte", task: "Stream the Notion import in pages of 50 and resume after a timeout." }, { bot: "Pixel", task: "Design the import progress screen." }], note: "Import first: it blocks two checklist items." };
  await sql("INSERT INTO loops (run_id, goal, max_loops, budget_usd, loop_no, spent_usd, checklist, next, history, sessions, steers, paused) VALUES (?, ?, 5, 10, 2, 1.92, ?, ?, ?, '{}', '[]', 0)", loopId, "Get the onboarding checklist to 100% done", JSON.stringify(checklist), JSON.stringify(next), JSON.stringify(history));
  let ls = 0;
  for (const it of [
    { kind: "status", status: "running", at: ago(95) },
    { kind: "loop", text: "Plan", loop: { phase: "plan", n: 0, maxLoops: 5, checklist: checklist.map((c) => ({ ...c, done: false, evidence: "" })), budgetUsd: 10, spentUsd: 0.18 }, at: ago(94) },
    { kind: "loop", text: "Loop 1", loop: { phase: "start", n: 1, maxLoops: 5, directions: [{ bot: "Byte", task: "Send the welcome email on signup." }, { bot: "Pixel", task: "Rewrite the empty states." }] }, at: ago(93) },
    { kind: "message", bot: "Byte", text: "Welcome email is queued on signup; added an e2e test.", at: ago(70) },
    { kind: "message", bot: "Pixel", text: "Empty states rewritten for 7 screens.", at: ago(66) },
    { kind: "loop", text: history[0].assessment, loop: { phase: "review", n: 1, maxLoops: 5, checklist: checklist.map((c, i) => (i < 2 ? c : { ...c, done: false })), achieved: false, spentUsd: 1.31, budgetUsd: 10 }, at: ago(64) },
    { kind: "loop", text: "Loop 2", loop: { phase: "start", n: 2, maxLoops: 5, directions: next.directions }, at: ago(63) },
    { kind: "activity", bot: "Byte", text: "Bash: npm run test -- import/notion", at: ago(20) },
  ]) {
    ls += 1;
    await sql("INSERT INTO run_events (run_id, seq, json) VALUES (?, ?, ?)", loopId, ls, JSON.stringify({ id: `${loopId}-${ls}`, ...it }));
  }

  // ---- approvals waiting for you (Activity), as approvals.ts writes them ----
  const approvals = [
    { id: deployApproval, chat: launch.id, run: runDeploy, bot: byte.id, tool: "bash", command: "./scripts/deploy.sh staging --migrate", reason: "deploys to a shared environment and runs database migrations", at: ago(6) },
    { id: id("apr"), chat: launch.id, run: runE2E, bot: byte.id, tool: "bash", command: "git push --force-with-lease origin fix/flaky-checkout-e2e", reason: "rewrites history on a remote branch", at: ago(3) },
    { id: id("apr"), chat: growth.id, run: null, bot: ledger.id, tool: "bash", command: "psql \"$WAREHOUSE_URL\" -c \"DELETE FROM events WHERE ts < now() - interval '400 days'\"", reason: "this bot asks before every command", at: ago(18) },
  ];
  for (const a of approvals) {
    await sql("INSERT INTO approvals (id, chat_id, run_id, bot_id, tool, command, reason, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)", a.id, a.chat, a.run, a.bot, a.tool, a.command, a.reason, a.at);
  }
  await sql("INSERT INTO approvals (id, chat_id, run_id, bot_id, tool, command, reason, status, created_at, decided_at, decided_by) VALUES (?, ?, ?, ?, 'bash', ?, ?, 'allowed', ?, ?, 'user')", id("apr"), launch.id, runE2E, byte.id, "npm install --save-dev @playwright/test@latest", "installs packages", ago(227), ago(226));

  // ---- the team chat's thread ----
  const pricingPage = "| Plan | Price | Who it's for |\n|---|---|---|\n| Free | $0 | Up to 3 people, 1 GB |\n| Team | $8 / seat / month | Shared AI credits, unlimited pages |\n| Business | $15 / seat / month | SSO, audit log, priority support |";
  const launchThread: LaneEntry[] = [
    { id: `goal-${NOW - 600 * 60_000}`, kind: "goal", text: launch.goal, at: ago(600) },
    user("Morning team! Where are we on the beta launch? Quick status and what's blocking, please.", ago(240)),
    bot(
      nova,
      "## Beta launch: status\n\nWe're **on track for March 14**, with one real risk.\n\n| Workstream | Owner | Status |\n|---|---|---|\n| Checkout & billing | Byte | 🟡 e2e tests flaky |\n| Pricing page | Pixel | 🟢 copy done, hero in progress |\n| Competitor research | Scout | 🟢 running now |\n| Onboarding | Byte + Pixel | 🟡 2 of 4 items done |\n\n**Blocking:**\n1. The checkout e2e suite fails about 1 run in 5, so we can't trust CI before the launch freeze.\n2. Import from Notion times out on big workspaces.\n\nI've handed the flaky tests to Byte. The full plan is in the [launch plan](https://tidepool.example.com/launch) page in the Library.",
      ago(238),
      [{ tool: "memory", input: { command: "view", path: "/team/plan.md" }, result: "# Launch plan\n- [x] Staging environment\n- [ ] Checkout e2e green\n- [ ] Pricing page live" }],
    ),
    { id: id("ent"), kind: "handoff", botId: nova.id, toBotId: byte.id, text: "Find out why the checkout e2e tests flake on CI and fix them. Report back with the root cause.", at: ago(237) },
    bot(
      byte,
      "Found it. The coupon test waits for `#order-total` to stop moving, but the discount row slides in and **shifts the total by 32 px** mid-assertion. On slow CI runners that animation is still going when the check runs.\n\nThe fix is to wait on the text, not the layout:\n\n```ts\n// tests/e2e/checkout/checkout-coupon.spec.ts\nawait page.getByLabel('Coupon').fill('LAUNCH20');\nawait page.getByRole('button', { name: 'Apply' }).click();\nawait expect(page.getByTestId('order-total')).toHaveText('$38.40');\n```\n\nI'm running the whole checkout suite 5× in the background to make sure nothing else flakes, and I'll open a PR when it's green.",
      ago(231),
      [
        { tool: "bash", command: "npx playwright test tests/e2e/checkout --repeat-each 3 --reporter line", output: "Running 27 tests using 4 workers\n  ✘ checkout-coupon.spec.ts:41 › applies a coupon (12.1s)\n  ✘ checkout-coupon.spec.ts:41 › applies a coupon (11.8s)\n  25 passed, 2 failed (1.2m)", exit: 1 },
        { tool: "bash", command: "git log --oneline -5 -- src/checkout", output: "a41c9e2 Animate the discount row\n7d03b11 Show savings in the summary\n2f9a0c4 Coupon field on checkout", exit: 0 },
        { tool: "write_file", path: "/workspace/repo/tests/e2e/checkout/checkout-coupon.spec.ts", content: "import { test, expect } from '@playwright/test';\n// waits on text, not position\n" },
        { tool: "start_background_task", input: { task: "Run the checkout e2e suite 5× and fix what flakes" }, result: `Started run ${runE2E}.` },
      ],
      { lead: "Let me reproduce it first." },
    ),
    { id: `run-${runE2E}-start`, kind: "note", botId: byte.id, text: "☁️ Working on it in the background: Run the checkout e2e suite 5× and fix what flakes", runId: runE2E, at: ago(230) },
    user("@Scout can you check what competitors charge for team plans? I want to sanity-check $8 a seat.", ago(200)),
    bot(
      scout,
      "On it. A quick first pass says $8 is reasonable: Notion charges $10 per seat and Craft $8, both with free tiers. I've started a deeper run that reads each pricing page and notes what's bundled, so we compare like with like. Results land here when it's done.",
      ago(195),
      [
        { tool: "web_search", query: "note taking app team plan price per seat 2026", results: "1. Notion pricing — notion.com/pricing\n2. Craft pricing — craft.do/pricing\n3. Best team note apps compared (2026) — zapier.com" },
        { tool: "read_page", url: "https://www.notion.com/pricing", text: "Plus $10 per seat/month billed annually…" },
        { tool: "start_background_task", input: { task: "Competitor pricing deep-dive" }, result: `Started run ${runPricing}.` },
      ],
    ),
    {
      id: `run-${runPricing}-end-1`,
      kind: "note",
      runId: runPricing,
      botId: scout.id,
      text: "☁️ Background run finished: Competitor pricing deep-dive: team plans of the top 5 note apps",
      detail: `Run ${runPricing}, started by Scout from this chat. It finished. Spent $0.84.`,
      report: "STATUS: done\n\n$8 per seat with a generous free tier puts Tidepool in the middle of the pack. Nobody bundles shared AI credits yet: that's our opening.",
      at: ago(172),
    },
    bot(
      scout,
      "The deep-dive is back. **$8 a seat holds up**, and we can justify it with something nobody else offers:\n\n- **Notion** — $10, AI is a paid add-on\n- **Craft** — $8, strong docs, weak tasks\n- **Bear** — $3, no real team plan\n- **Mem** — $12, no free tier\n\nNone of them bundle shared AI credits. I'd lead the pricing page with that. Sources and the full table are in the Library under *Competitor pricing*.",
      ago(170),
      [{ tool: "save_page", input: { title: "Competitor pricing" }, result: "Saved the page Competitor pricing." }],
    ),
    user("Love it. Pixel, can you mock the pricing page hero around the shared-AI angle?", ago(26)),
    bot(
      pixel,
      "Here are three directions for the hero, each a different first impression:\n\n1. **Calm & minimal** — big headline, one line of copy, the price table right under it.\n2. **Bold gradient** — tide-blue gradient, the shared-AI credits as a glowing badge.\n3. **Product first** — a real screenshot of a team page with AI suggestions in it.\n\nThe current table I'm designing around:\n\n" +
        pricingPage +
        "\n\nSketches are in `/workspace/design/pricing-hero/`.",
      ago(21),
      [
        { tool: "write_file", path: "/workspace/design/pricing-hero/options.md", content: "# Pricing hero options\n1. Calm\n2. Bold\n3. Product first\n" },
        { tool: "todo", input: { action: "update", n: 2, status: "waiting" }, result: "#2 is now waiting on the user." },
      ],
      { ask: { question: "Which hero direction should I take to high fidelity?", options: ["Calm & minimal", "Bold gradient", "Product first"], other: true } },
    ),
  ];
  await thread(launch.id, launchThread);

  // ---- the second team's thread ----
  await thread(growth.id, [
    { id: `goal-${NOW - 3000 * 60_000}`, kind: "goal", text: growth.goal, at: ago(3000) },
    user("How did activation do last week? Anything we should try?", ago(340)),
    bot(
      ledger,
      "Activation (a team creates 3+ pages in week one) was **41.2%**, flat on the week before.\n\n| Week | New teams | Activated | Rate |\n|---|---|---|---|\n| Nov 24 | 812 | 329 | 40.5% |\n| Dec 1 | 846 | 349 | 41.3% |\n| Dec 8 | 879 | 362 | 41.2% |\n\nTeams that import something on day one activate at **68%**. My suggestion: put import in the onboarding checklist, and A/B it for two weeks.",
      ago(335),
      [{ tool: "bash", command: "python scripts/activation.py --weeks 3 --format md", output: "week,new,activated,rate\n2026-11-24,812,329,0.405\n2026-12-01,846,349,0.413\n2026-12-08,879,362,0.412", exit: 0 }],
    ),
    { id: id("ent"), kind: "handoff", botId: ledger.id, toBotId: scout.id, text: "Find two or three public write-ups of onboarding experiments that pushed import early.", at: ago(334) },
    bot(scout, "Two good ones: Linear's onboarding teardown and a Figma growth talk. Both saw activation lift when import came first. Links are in findings.md.", ago(330), [{ tool: "web_search", query: "onboarding experiment import first activation lift", results: "1. How Linear onboards teams — linear.app/blog\n2. Figma growth: the first five minutes — youtube.com" }]),
    { id: `run-${runImport}-end-1`, kind: "note", runId: runImport, text: "☁️ Background run failed: Import last month's analytics export into the warehouse", report: "The warehouse refused the connection: WAREHOUSE_URL isn't set for this team. Add it as a secret in Settings → Secrets and run this again.", at: ago(512) },
  ]);

  // ---- the solo chat ----
  await thread(desk.id, [
    user("Write me an outline for the launch blog post. Audience: small teams tired of juggling five tools.", ago(1440)),
    bot(
      quill,
      "# One calm place for your team's work\n\n**Hook:** Your team's notes live in one app, tasks in another, and the AI in a third tab nobody remembers to open.\n\n## Outline\n1. **The juggling problem** — five tools, three logins, zero context.\n2. **What Tidepool does** — notes, tasks and a shared AI that has read them.\n3. **Three moments it helps** — the Monday plan, the handoff, the \"where was that doc?\"\n4. **Pricing in one line** — free for 3, $8 a seat after.\n5. **Try it** — the beta is open today.\n\n> Tone: warm, plain, a little dry. No \"revolutionize\".",
      ago(1438),
    ),
    user("Great. Make the hook punchier, two options.", ago(1430)),
    bot(quill, "1. *Five tools. Three logins. One very tired team.*\n2. *Your notes, your tasks and your AI finally talk to each other.*\n\nI'd go with the first: it names the pain before the product.", ago(1429)),
  ]);

  // chats list order: newest conversation first
  await sql("UPDATE chats SET updated_at = ? WHERE id = ?", ago(21), launch.id);
  await sql("UPDATE chats SET updated_at = ? WHERE id = ?", ago(330), growth.id);
  await sql("UPDATE chats SET updated_at = ? WHERE id = ?", ago(1429), desk.id);
  await sql("UPDATE bots SET updated_at = ?", ago(4000));

  // ---- open work (/todos) ----
  await api("POST", `/chats/${launch.id}/todos`, { title: "Draft the launch announcement email" });
  await api("POST", `/chats/${launch.id}/todos`, { title: "Set up the staging environment" });
  await api("PATCH", `/chats/${launch.id}/todos/2`, { status: "done", note: "Staging is up at staging.tidepool.example.com" });
  // what the bots keep with their todo tool (todos.ts addTodo, by a bot)
  for (const t of [
    { title: "Fix the flaky checkout e2e tests", status: "open", owner: byte.name, run: runE2E, note: "45/45 passing on the last round; full suite running", by: "bot" },
    { title: "Pricing page hero mockups", status: "waiting", owner: pixel.name, run: null, note: "Waiting on you to pick a direction", by: "bot" },
    { title: "Make Notion import work for 500-page workspaces", status: "open", owner: byte.name, run: loopId, note: null, by: "auto" },
  ]) {
    const r = await db.prepare("SELECT COALESCE(MAX(n), 0) AS n FROM todos WHERE chat_id = ?").bind(launch.id).first<{ n: number }>();
    await sql("INSERT INTO todos (chat_id, n, title, status, owner, run_id, note, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", launch.id, (r?.n ?? 0) + 1, t.title, t.status, t.owner, t.run, t.note, t.by, ago(200), ago(20));
  }
  await api("POST", `/chats/${growth.id}/todos`, { title: "Set up the import-first onboarding A/B test" });

  // ---- automations: schedules, heartbeat, a trigger ----
  await api("POST", "/routines", { chatId: launch.id, name: "Monday launch review", cron: "0 9 * * 1", timezone: TZ, prompt: "Review the launch plan against last week's progress and post a short status.", budgetUsd: 1 });
  await api("POST", "/routines", { chatId: launch.id, botId: byte.id, name: "Nightly dependency check", cron: "30 2 * * *", timezone: TZ, prompt: "Check for outdated or vulnerable dependencies and open a PR for safe updates.", budgetUsd: 0.5 });
  const paused = await api("POST", "/routines", { chatId: launch.id, botId: scout.id, name: "Friday competitor watch", cron: "0 16 * * 5", timezone: TZ, prompt: "Check competitors' changelogs and pricing pages for anything new this week.", budgetUsd: 0.5 });
  await api("PATCH", `/routines/${paused.id}`, { paused: true });
  await api("POST", "/routines", { chatId: growth.id, botId: ledger.id, name: "Morning metrics digest", cron: "0 8 * * 1-5", timezone: TZ, prompt: "Post weekly active teams, activation and anything unusual in the funnel." });
  await sql("UPDATE routines SET last_run_id = ? WHERE name = 'Morning metrics digest'", runDigest);
  await api("PUT", `/chats/${launch.id}/heartbeat`, { every: "4h", activeStart: 8, activeEnd: 22, timezone: TZ });
  await api("PUT", `/chats/${launch.id}/heartbeat/checklist`, {
    content: "# Heartbeat checklist\n\n- Failing checks on open pull requests in /workspace/repo\n- Tasks in plan.md past their date\n- Follow-ups promised to the user\n- Staging is up (curl https://staging.tidepool.example.com/health)\n",
  });
  const { trigger } = await api("POST", "/triggers", { chatId: launch.id, botId: byte.id, name: "GitHub: failed CI on main", kind: "github", prompt: "CI failed on main. Find the failing job, reproduce it, and fix it or explain what's wrong.", events: ["workflow_run.completed", "check_suite.completed"], budgetUsd: 1 });
  for (const [m, status, event, summary] of [
    [380, "started", "workflow_run.completed", "CI failed on main (run #482): checkout-coupon.spec.ts"],
    [1900, "ignored", "check_suite.completed", "Checks passed: nothing to do"],
    [2600, "started", "workflow_run.completed", "CI failed on main (run #471): lint"],
  ] as const) {
    await sql("INSERT INTO trigger_events (id, trigger_id, delivery_id, at, event, status, run_id, summary) VALUES (?, ?, ?, ?, ?, ?, NULL, ?)", id("tev"), trigger.id, `gh-${hex(8)}`, ago(m), event, status, summary);
  }
  await sql("UPDATE triggers SET fired = 2, last_fired = ? WHERE id = ?", ago(380), trigger.id);

  // ---- goals, with history (as goals.ts reportMetric records it) ----
  const signups = await api("POST", "/goals", { chatId: launch.id, title: "500 beta signups in launch week", outcome: "Enough real teams on the beta to learn what sticks", metric: "beta signups", unit: "signups", target: 500, direction: "up", cadence: "0 9 * * *", timezone: TZ, budgetUsd: 0.5 });
  const latency = await api("POST", "/goals", { chatId: launch.id, title: "Checkout under 300 ms", outcome: "Checkout feels instant on a phone", metric: "checkout p95 latency", unit: "ms", target: 300, direction: "down", cadence: "0 10 * * 1", timezone: TZ });
  const wat = await api("POST", "/goals", { chatId: growth.id, title: "Weekly active teams +20%", outcome: "More teams come back every week", metric: "weekly active teams", unit: "teams", target: 1450, direction: "up", cadence: "0 8 * * 1", timezone: TZ });
  const history2 = async (g: { id: string }, values: [number, number, string][], bot: string) => {
    for (const [m, v, evidence] of values) await sql("INSERT INTO goal_values (goal_id, at, value, evidence, run_id, bot) VALUES (?, ?, ?, ?, NULL, ?)", g.id, ago(m), v, evidence, bot);
    const last = values[values.length - 1];
    await sql("UPDATE goals SET value = ?, updated_at = ? WHERE id = ?", last[1], ago(last[0]), g.id);
  };
  await history2(signups, [
    [8640, 64, "SELECT count(*) FROM waitlist WHERE confirmed: 64"],
    [7200, 118, "SELECT count(*) FROM waitlist WHERE confirmed: 118"],
    [5760, 171, "waitlist count after the newsletter mention: 171"],
    [4320, 203, "SELECT count(*) FROM waitlist WHERE confirmed: 203"],
    [2880, 264, "Product Hunt teaser drove 61 signups; total 264"],
    [1440, 311, "SELECT count(*) FROM waitlist WHERE confirmed: 311"],
    [180, 347, "SELECT count(*) FROM waitlist WHERE confirmed: 347"],
  ], "Nova");
  await history2(latency, [
    [30240, 520, "k6 run checkout.js: p95 520 ms over 2,000 requests"],
    [20160, 455, "k6 run checkout.js: p95 455 ms after caching the price lookup"],
    [10080, 380, "k6 run checkout.js: p95 380 ms after moving tax to the edge"],
    [600, 342, "k6 run checkout.js: p95 342 ms"],
  ], "Byte");
  await history2(wat, [
    [40320, 1160, "python scripts/wau.py: 1,160"],
    [30240, 1191, "python scripts/wau.py: 1,191"],
    [20160, 1210, "python scripts/wau.py: 1,210"],
    [10080, 1236, "python scripts/wau.py: 1,236"],
    [300, 1284, "python scripts/wau.py: 1,284"],
  ], "Ledger");

  // ---- memory: shared, each bot's own, about you (memoryview.ts, applied like any edit) ----
  const mem = (chatId: string, scope: string, path: string, content: string, botId?: string) => api("PUT", `/chats/${chatId}/memory/file`, { scope, botId, path, content });
  await mem(launch.id, "shared", "/plan.md", "# Launch plan\n\nBeta opens **March 14**.\n\n## Milestones\n- [x] Staging environment (Byte)\n- [x] Pricing decided: $8 / seat (Scout, Nova)\n- [ ] Checkout e2e green (Byte)\n- [ ] Pricing page live (Pixel, Byte)\n- [ ] Launch post and emails (Quill via Nova)\n\n## Owners\n| Area | Owner |\n|---|---|\n| Engineering | Byte |\n| Design | Pixel |\n| Research | Scout |\n");
  await mem(launch.id, "shared", "/decisions.md", "# Decisions\n\n- 2026-11-28 — Team plan at $8 / seat; free for up to 3 people.\n- 2026-12-03 — Ship without SSO; it goes in Business later.\n- 2026-12-09 — Lead the pricing page with shared AI credits.\n");
  await mem(launch.id, "shared", "/findings.md", "# Findings\n\n- Notion Plus is $10 / seat, AI extra (notion.com/pricing, checked Dec 11).\n- Craft Team is $8 / seat (craft.do/pricing, checked Dec 11).\n- Nobody bundles shared AI credits.\n");
  await mem(launch.id, "bot", "/notes.md", "# Byte's notes\n\n- CI runners are slow: wait on text, never on layout, in e2e tests.\n- `npm run test:e2e` takes ~6 minutes; run it in the background.\n- Staging deploys need the user's OK (migrations).\n", byte.id);
  await mem(launch.id, "bot", "/style.md", "# Pixel's style notes\n\n- Tide blue #1E6FD9, sand #F4EDE4.\n- Inter for UI, 8-pt grid.\n- The user likes calm over flashy.\n", pixel.id);
  await mem(launch.id, "user", "/preferences.md", "# About you\n\n- Founder of Tidepool; mornings are for planning, afternoons for calls.\n- Likes short status updates with a table.\n- Prefers British spelling in customer-facing copy.\n");

  // ---- learning: what bots noted and proposed (some wait for your OK) ----
  const ops = (b: Record<string, unknown>) => api("POST", "/brain/ops", b);
  await ops({ op: "remember", botId: scout.id, chatId: launch.id, store: "team", path: "/findings.md", note: "Mem's pricing page blocks scripted reads; use their docs page instead.", reason: "a fetch failed during the pricing run" });
  await ops({ op: "remember", botId: byte.id, chatId: launch.id, store: "bot", path: "/notes.md", note: "The checkout summary animates the discount row: tests must not wait on its position.", reason: "root cause of the flaky e2e tests" });
  await ops({ op: "remember", botId: nova.id, chatId: launch.id, store: "you", path: "/preferences.md", note: "Wants the launch blockers listed first in every status update.", reason: "the user asked for blockers first twice" });
  await ops({
    op: "propose_skill",
    botId: byte.id,
    chatId: launch.id,
    name: "deflake-e2e",
    description: "Find and fix flaky end-to-end tests",
    whenToUse: "A Playwright or Cypress test passes locally but fails on CI some of the time.",
    body: "# Deflake an e2e test\n\n1. Reproduce: run the spec with `--repeat-each 5`.\n2. Read the failure: timeouts on position or visibility usually mean an animation.\n3. Wait on text or state, never on layout.\n4. Run the suite 5× again before calling it fixed.\n",
    reason: "worked for the checkout tests",
  });
  await ops({
    op: "propose_skill",
    botId: scout.id,
    chatId: launch.id,
    name: "pricing-teardown",
    description: "Compare competitors' pricing like for like",
    whenToUse: "The user asks what competitors charge, or whether a price is right.",
    body: "# Pricing teardown\n\n1. List the 4-6 products people actually compare us to.\n2. For each: price per seat, free tier, what's bundled, what's extra.\n3. Date every source.\n4. End with one takeaway, not a table dump.\n",
    reason: "the user liked the pricing deep-dive",
  });
  await ops({
    op: "propose_skill",
    botId: ledger.id,
    chatId: growth.id,
    name: "weekly-metrics-digest",
    description: "A short weekly digest of the core growth metrics",
    whenToUse: "The morning digest schedule, or when the user asks how the week went.",
    body: "# Weekly metrics digest\n\n- Weekly active teams with week-over-week change\n- Activation rate (3+ pages in week one)\n- One thing that looks unusual, or 'nothing unusual'\n\nShow the script behind each number.\n",
    reason: "the user reads it every morning",
  });
  // usage of the applied skills (learning.ts skill_stats)
  const applied = (await db.prepare("SELECT path, version_id FROM learning WHERE kind = 'skill' AND status = 'applied' AND version_id IS NOT NULL").all<{ path: string; version_id: string }>()).results;
  for (const a of applied) {
    const name = a.path.replace(/^\/+/, "").split("/")[0];
    await sql("INSERT INTO skill_stats (skill, version_id, prev_version_id, uses, ups, downs, created_at) VALUES (?, ?, NULL, 14, 6, 1, ?) ON CONFLICT(skill, version_id) DO UPDATE SET uses = 14, ups = 6, downs = 1", name, a.version_id, ago(3000));
  }
  // a problem a bot reported (Skills → problems), as the report_problem tool records it
  await sql("INSERT INTO problems (id, chat_id, run_id, bot, what, details, status, created_at) VALUES (?, ?, ?, 'Ledger', ?, ?, 'open', ?)", id("prob"), growth.id, runImport, "The warehouse refuses connections: WAREHOUSE_URL isn't set for this team", "python scripts/import_events.py failed with psycopg.OperationalError. Add WAREHOUSE_URL as a secret for the Growth lab team.", ago(511));
  // learning entries are listed newest first: spread them over the last day so the list reads naturally
  const rows = (await db.prepare("SELECT id FROM learning ORDER BY created_at").all<{ id: string }>()).results;
  for (let i = 0; i < rows.length; i++) await sql("UPDATE learning SET created_at = ? WHERE id = ?", ago(1400 - Math.round((i * 1300) / Math.max(rows.length - 1, 1))), rows[i].id);

  // ---- Library pages (chatlane.ts savePage) ----
  const page = (chatId: string, title: string, markdown: string, m: number) => sql("INSERT INTO pages (chat_id, title, markdown, updated_at) VALUES (?, ?, ?, ?)", chatId, title, markdown, ago(m));
  await page(launch.id, "Beta launch plan", "# Beta launch plan\n\n**Launch day:** Friday, March 14\n**Goal:** 500 signups in the first week\n\n## Timeline\n| Date | Milestone | Owner |\n|---|---|---|\n| Feb 28 | Feature freeze | Byte |\n| Mar 3 | Pricing page live | Pixel |\n| Mar 10 | Launch post scheduled | Quill |\n| Mar 14 | Beta opens | Everyone |\n\n## Channels\n- Product Hunt (12:01 PT)\n- Newsletter to 2,300 waitlist people\n- Founder posts on LinkedIn and X\n\n## Risks\n1. **Flaky checkout tests** block the release train. *Owner: Byte.*\n2. **Notion import** times out above ~300 pages. *Owner: Byte.*\n\n> Rule of thumb: nothing ships on launch day that wasn't on staging the day before.\n", 230);
  await page(launch.id, "Competitor pricing", "# Competitor pricing\n\n*Checked December 11. Prices per seat per month, billed yearly.*\n\n| App | Team plan | Free tier | AI |\n|---|---|---|---|\n| Notion | $10 | Yes | +$8 add-on |\n| Craft | $8 | Yes | Included, limited |\n| Bear | $3 | Yes | None |\n| Mem | $12 | No | Included |\n| **Tidepool** | **$8** | **Yes, 3 people** | **Shared credits** |\n\n## Takeaway\nWe're mid-priced, and the only one with **shared AI credits** for the whole team. Lead with that.\n\n## Sources\n- [notion.com/pricing](https://www.notion.com/pricing)\n- [craft.do/pricing](https://www.craft.do/pricing)\n- [bear.app/pricing](https://bear.app/pricing)\n", 170);
  await page(growth.id, "Activation experiment brief", "# Import-first onboarding\n\n**Hypothesis:** teams that import on day one activate at 68% vs 41%.\n\n**Test:** 50/50 split, two weeks, primary metric activation.\n", 320);

  // ---- the team machine: a few files in /workspace (the file tools' route) ----
  const put = (path: string, content: string) => api("POST", `/chats/${launch.id}/machine/files/write`, { path, content });
  await put("/workspace/README.md", "# Tidepool launch workspace\n\n- repo/ — the app\n- design/ — mockups\n- research/ — notes with sources\n");
  await put("/workspace/repo/package.json", JSON.stringify({ name: "tidepool", private: true, scripts: { dev: "vite", test: "vitest", "test:e2e": "playwright test" } }, null, 2) + "\n");
  await put("/workspace/repo/src/checkout/Summary.tsx", "export function Summary({ total }: { total: string }) {\n  return <p data-testid=\"order-total\">{total}</p>;\n}\n");
  await put("/workspace/repo/tests/e2e/checkout/checkout-coupon.spec.ts", "import { test, expect } from '@playwright/test';\n\ntest('applies a coupon', async ({ page }) => {\n  await page.goto('/checkout');\n  await page.getByLabel('Coupon').fill('LAUNCH20');\n  await page.getByRole('button', { name: 'Apply' }).click();\n  await expect(page.getByTestId('order-total')).toHaveText('$38.40');\n});\n");
  await put("/workspace/design/pricing-hero/options.md", "# Pricing hero options\n\n1. Calm & minimal\n2. Bold gradient\n3. Product first\n");
  await put("/workspace/research/pricing.md", "# Pricing research\n\nSee the Library page *Competitor pricing*.\n");

  // ---- settings: your rules, Auto review, spend caps ----
  await api("POST", "/rules", { kind: "command", pattern: "rm -rf /*", action: "block", note: "Never wipe the machine" });
  await api("POST", "/rules", { kind: "command", pattern: "git push --force*", action: "ask", note: "Force-pushes need my OK" });
  await api("POST", "/rules", { kind: "host", pattern: "*.stripe.com", action: "ask", botId: byte.id, note: "Billing calls only with my OK" });
  await api("PUT", "/settings/review", { mode: "on" });
  await api("PUT", "/settings/limits", { dailyUsd: 15, hourlyUsd: 4, maxConcurrentRuns: 3 });
  // today's spend (meter.ts writes one row per priced model call)
  for (const [m, source, usd, chat, runId] of [
    [300, "run", 0.12, growth.id, runDigest],
    [240, "chat", 0.06, launch.id, null],
    [231, "chat", 0.09, launch.id, null],
    [190, "run", 0.84, launch.id, runPricing],
    [95, "loop", 1.92, launch.id, loopId],
    [230, "run", 0.37, launch.id, runE2E],
    [21, "chat", 0.05, launch.id, null],
    [14, "run", 0.21, launch.id, runDeploy],
  ] as const) {
    await sql("INSERT INTO spend (at, source, run_id, chat_id, model, usd, notional) VALUES (?, ?, ?, ?, ?, ?, 0)", ago(m), source, runId, chat, MODES.build.model, usd);
  }
  // a connected MCP server (mcphub.ts row; no network needed to show it)
  await sql(
    "INSERT INTO connections (id, name, url, auth, chat_id, secret_enc, status, last_error, created_at, updated_at, kind, origin, enabled, bot_ids, tools_json, approved_json, modes_json) VALUES (?, 'linear', 'https://mcp.linear.app/mcp', 'oauth', NULL, NULL, 'connected', NULL, ?, ?, 'remote', 'user', 1, NULL, ?, '{}', ?)",
    `conn_${hex(8)}`, ago(5000), ago(600),
    JSON.stringify([
      { name: "list_issues", description: "List issues in a team or project", annotations: { readOnlyHint: true } },
      { name: "create_issue", description: "Create a new issue" },
      { name: "update_issue", description: "Change an issue's status, assignee or title" },
    ]),
    JSON.stringify({ list_issues: "allow", create_issue: "ask", update_issue: "ask" }),
  );

  const counts = (await db.prepare("SELECT (SELECT COUNT(*) FROM bots) AS bots, (SELECT COUNT(*) FROM chats) AS chats, (SELECT COUNT(*) FROM lane_entries) AS entries, (SELECT COUNT(*) FROM runs) AS runs, (SELECT COUNT(*) FROM approvals WHERE status = 'pending') AS approvals, (SELECT COUNT(*) FROM learning) AS learning, (SELECT COUNT(*) FROM goals) AS goals, (SELECT COUNT(*) FROM pages) AS pages").first())!;
  console.log(`seeded: ${Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(", ")}`);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
