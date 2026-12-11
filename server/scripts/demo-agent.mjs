#!/usr/bin/env node
/**
 * The demo server's model: a fake model provider on 127.0.0.1 that speaks the Anthropic Messages API (the
 * protocol every model call in Forge goes through, gateway.ts), so bots answer on a local demo server with no
 * network and no keys. Used by scripts/demo-server.sh; never point a real server at it.
 *
 *   node scripts/demo-agent.mjs [--port N] [--parent PID]
 *
 * Prints `FORGE_DEMO_AGENT_PORT=<port>` once listening. With --parent it exits when that process does.
 *
 * Why a model and not FORGE_AGENT_BIN: a chat message is answered by the chat lane (chatlane.ts), which streams
 * /v1/messages through the gateway; the agent binary only runs background work. So this answers /v1/messages:
 * - streaming (what the chat lane asks for): message_start, a text block streamed word by word over about 3 to
 *   6 seconds, message_delta, message_stop. Replies vary: paragraphs, a list, sometimes a code block or a table,
 *   some short and some long.
 * - about one reply in three first runs a harmless `bash` step (when the bot has the tool), and answers once the
 *   tool result comes back.
 * - not streaming (the server's own calls): a short text, or `{}` when JSON output is asked for.
 * - /v1/messages/count_tokens: an estimate.
 * Usage is reported as a few tokens per call, so the demo's spend caps never stop it.
 * The same request always gets the same reply (picked from a hash of the conversation), so tests are repeatable.
 */
import { createServer } from "node:http";

const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const port = Number(opt("--port") ?? 0);
const parent = Number(opt("--parent") ?? 0);
/** Milliseconds per streamed word (FORGE_DEMO_AGENT_SPEED=0 streams instantly, for tests). */
const speed = Number(process.env.FORGE_DEMO_AGENT_SPEED ?? 1);

// ---------- what the bots say ----------

const OPENERS = [
  "Good question. Here is how I would think about it.",
  "I looked into this. Short version: it is doable, with a couple of caveats.",
  "Done. Here is what I found and what I would do next.",
  "Sure. Let me lay it out step by step.",
  "Here is the plan, kept short so you can skim it.",
  "That makes sense. A few thoughts before we commit to it.",
];
const PARAGRAPHS = [
  "The launch checklist is mostly green. The two open items are the pricing page copy and the onboarding email, and neither blocks the beta. I would ship the beta on Thursday and finish both before the public launch.",
  "The numbers from last week look steady: sign-ups are up about **12%**, activation is flat, and churn in the first week dropped after the new welcome flow. The welcome flow is the change worth keeping.",
  "One risk: the import job still times out on very large workspaces. It only affects a handful of accounts, but those are our biggest customers, so I would fix it before we invite them.",
  "I checked the repository and the tests pass on `main`. The flaky test in the billing suite is a timing issue, not a real failure; I can make it deterministic in about an hour.",
  "If we keep the scope as it is, the team can finish in about two weeks. If we add the mobile export, plan for three, because it needs a design pass first.",
  "The feedback from the interviews was consistent: people love the speed, they are confused by the settings page, and they want a way to share a single result without inviting someone to the whole team.",
  "I would not rewrite the sync engine now. It is ugly, but it works, and the rewrite would take the two people we need most for the launch. Let us revisit it next quarter with real usage data.",
  "There is a cheaper option: keep the current provider for production and move the nightly batch jobs to spot instances. That alone cuts the bill by roughly a third without touching the product.",
];
const LISTS = [
  ["Freeze the feature list today", "Write the release notes tomorrow", "Run the full regression suite on Wednesday", "Ship the beta on Thursday morning"],
  ["**Pricing page**: final copy from Mira, then a quick legal check", "**Onboarding email**: two variants, A/B tested for a week", "**Import timeouts**: raise the batch size limit and add a retry", "**Docs**: one page per integration, with screenshots"],
  ["Ask the three biggest customers for a 20 minute call", "Summarise what they say in the shared notes", "Pick the one change that helps all three", "Decide by Friday"],
  ["Keep the free tier", "Add an annual plan with two months free", "Drop the legacy plan for new sign-ups only"],
];
const CODES = [
  ["ts", 'export async function retry<T>(fn: () => Promise<T>, tries = 3): Promise<T> {\n  let last: unknown;\n  for (let i = 0; i < tries; i++) {\n    try {\n      return await fn();\n    } catch (e) {\n      last = e;\n      await new Promise((r) => setTimeout(r, 2 ** i * 250));\n    }\n  }\n  throw last;\n}'],
  ["bash", "git checkout -b fix/import-timeouts\nnpm test -- billing\nnpm run build && npm run deploy:staging"],
  ["python", "import csv\n\nwith open('signups.csv') as f:\n    rows = list(csv.DictReader(f))\n\nweekly = {}\nfor r in rows:\n    weekly[r['week']] = weekly.get(r['week'], 0) + 1\nprint(weekly)"],
  ["sql", "SELECT plan, COUNT(*) AS accounts, SUM(mrr) AS mrr\nFROM subscriptions\nWHERE status = 'active'\nGROUP BY plan\nORDER BY mrr DESC;"],
];
const TABLES = [
  "| Item | Owner | Status |\n| --- | --- | --- |\n| Pricing page | Mira | In review |\n| Onboarding email | Byte | Drafted |\n| Import timeouts | Nova | In progress |\n| Docs | Quill | Not started |",
  "| Plan | Price | Seats |\n| --- | --- | --- |\n| Free | $0 | 1 |\n| Team | $12 / seat | Up to 50 |\n| Business | $24 / seat | Unlimited |",
  "| Week | Sign-ups | Activated |\n| --- | --- | --- |\n| 1 | 412 | 61% |\n| 2 | 455 | 63% |\n| 3 | 461 | 62% |",
];
const CLOSERS = [
  "Want me to start on the first item?",
  "Tell me which way you want to go and I will get it done.",
  "I can turn this into tasks for the team if that helps.",
  "Happy to go deeper on any of these.",
  "",
];
const COMMANDS = ["ls -la", "uname -a && date", "df -h . && echo ok", "echo \"checking the workspace\" && ls"];

function hash(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** A small seeded generator, so a conversation always gets the same reply. */
function rng(seed) {
  let x = seed || 1;
  return () => {
    x ^= x << 13;
    x ^= x >>> 17;
    x ^= x << 5;
    return (x >>> 0) / 4294967296;
  };
}
const pick = (r, list) => list[Math.floor(r() * list.length)];

function reply(seed, afterTool) {
  const r = rng(seed);
  const parts = [afterTool ? "That ran cleanly. Here is what it tells us." : pick(r, OPENERS)];
  const size = r(); // short, medium or long
  const paragraphs = size < 0.3 ? 1 : size < 0.75 ? 2 : 4;
  for (let i = 0; i < paragraphs; i++) parts.push(pick(r, PARAGRAPHS));
  if (size >= 0.3 || r() < 0.5) {
    const list = pick(r, LISTS);
    const ordered = r() < 0.5;
    parts.splice(2, 0, list.map((l, i) => `${ordered ? `${i + 1}.` : "-"} ${l}`).join("\n"));
  }
  if (r() < 0.35) {
    const [lang, code] = pick(r, CODES);
    parts.push("```" + lang + "\n" + code + "\n```");
  } else if (r() < 0.3) {
    parts.push(pick(r, TABLES));
  }
  if (size > 0.9) for (let i = 0; i < 3; i++) parts.push(pick(r, PARAGRAPHS));
  const closer = pick(r, CLOSERS);
  if (closer) parts.push(closer);
  return parts.join("\n\n");
}

// ---------- the protocol ----------

const lastMessage = (body) => (Array.isArray(body.messages) ? body.messages[body.messages.length - 1] : undefined);
function hasToolResult(msg) {
  return msg?.role === "user" && Array.isArray(msg.content) && msg.content.some((b) => b?.type === "tool_result");
}
const toolNames = (body) => new Set((Array.isArray(body.tools) ? body.tools : []).map((t) => t?.name));

/** Words and the spaces after them, so the streamed pieces add up to exactly the text. */
function pieces(text) {
  return text.match(/\S+\s*|\s+/g) ?? [];
}

function sse(res, type, data) {
  res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function stream(req, res, body) {
  const seed = hash(JSON.stringify(body.messages ?? []));
  const last = lastMessage(body);
  const afterTool = hasToolResult(last);
  const canBash = toolNames(body).has("bash") && body.tool_choice?.type !== "none";
  const useTool = !afterTool && canBash && seed % 3 === 0;
  const text = useTool ? "Let me check the machine first." : reply(seed, afterTool);
  const words = pieces(text);
  // 3 to 6 seconds for a full reply, whatever its length
  const total = 3000 + (seed % 3000);
  const per = Math.max(4, Math.min(120, total / Math.max(1, words.length))) * speed;
  let closed = false;
  req.on("close", () => (closed = true));
  res.on("close", () => (closed = true));

  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache", "request-id": `req_demo_${seed}` });
  const id = `msg_demo_${seed.toString(16)}${Date.now().toString(16)}`;
  const model = typeof body.model === "string" ? body.model : "demo";
  // token counts kept tiny: the server meters them as spend, and its caps must not stop a long demo
  const input = 10;
  sse(res, "message_start", { message: { id, type: "message", role: "assistant", model, content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: input, output_tokens: 1 } } });
  sse(res, "content_block_start", { index: 0, content_block: { type: "text", text: "" } });
  await sleep(250 * speed);
  for (const w of words) {
    if (closed) return;
    sse(res, "content_block_delta", { index: 0, delta: { type: "text_delta", text: w } });
    await sleep(per);
  }
  sse(res, "content_block_stop", { index: 0 });
  let stop = "end_turn";
  if (useTool) {
    const command = COMMANDS[seed % COMMANDS.length];
    const toolId = `toolu_demo_${seed.toString(16)}`;
    sse(res, "content_block_start", { index: 1, content_block: { type: "tool_use", id: toolId, name: "bash", input: {} } });
    sse(res, "content_block_delta", { index: 1, delta: { type: "input_json_delta", partial_json: JSON.stringify({ command }) } });
    sse(res, "content_block_stop", { index: 1 });
    stop = "tool_use";
  }
  sse(res, "message_delta", { delta: { stop_reason: stop, stop_sequence: null }, usage: { output_tokens: 10 } });
  sse(res, "message_stop", {});
  res.end();
}

function once(res, body) {
  const wantsJson = !!body.output_config?.format;
  const text = wantsJson ? "{}" : "Noted.";
  const json = { id: `msg_demo_${Date.now().toString(16)}`, type: "message", role: "assistant", model: body.model ?? "demo", content: [{ type: "text", text }], stop_reason: "end_turn", stop_sequence: null, usage: { input_tokens: 10, output_tokens: 2 } };
  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify(json));
}

const server = createServer(async (req, res) => {
  const path = (req.url ?? "").split("?")[0];
  let raw = "";
  for await (const c of req) raw += c;
  let body = {};
  try {
    body = raw ? JSON.parse(raw) : {};
  } catch {
    res.writeHead(400, { "content-type": "application/json" });
    return res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "body is not JSON" } }));
  }
  try {
    if (req.method === "POST" && path === "/v1/messages") return body.stream ? await stream(req, res, body) : once(res, body);
    if (req.method === "POST" && path === "/v1/messages/count_tokens") {
      res.writeHead(200, { "content-type": "application/json" });
      return res.end(JSON.stringify({ input_tokens: Math.ceil(raw.length / 4) }));
    }
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: `${path} is not part of the demo model` } }));
  } catch (e) {
    if (!res.headersSent) res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ type: "error", error: { type: "api_error", message: String(e?.message ?? e) } }));
  }
});

server.listen(port, "127.0.0.1", () => {
  console.log(`FORGE_DEMO_AGENT_PORT=${server.address().port}`);
});

if (parent > 0) {
  setInterval(() => {
    try {
      process.kill(parent, 0);
    } catch {
      process.exit(0);
    }
  }, 1000).unref();
}
