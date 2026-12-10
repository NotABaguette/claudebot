import { type Db, newId } from "./db.ts";
import { bad, nowIso } from "./http.ts";
import type { Decision } from "./policy.ts";
import { hostMatches } from "./secrets.ts";

/**
 * Your own rules, on top of each bot's machine policy. They are read from the database at every decision,
 * so a new rule applies to the very next command, request or tool call, including in runs already going.
 *  - command: shell commands (bash in chat, Bash in runs, the terminal's exec API)
 *  - host:    hosts the team machines reach through the egress proxy
 *  - tool:    tool names in runs and chat, e.g. mcp__github__* or WebFetch
 * A pattern is a case-insensitive substring (command), a host (*.example.com for subdomains), or a tool name
 * with * wildcards. /regex/ works for commands and tools.
 */

export type RuleKind = "command" | "host" | "tool";
export type RuleAction = "block" | "ask";

export interface Rule {
  id: string;
  kind: RuleKind;
  pattern: string;
  action: RuleAction;
  botId: string | null;
  note: string | null;
  createdAt: string;
}

interface RuleRow {
  id: string;
  kind: RuleKind;
  pattern: string;
  action: RuleAction;
  bot_id: string | null;
  note: string | null;
  created_at: string;
}

const view = (r: RuleRow): Rule => ({ id: r.id, kind: r.kind, pattern: r.pattern, action: r.action, botId: r.bot_id, note: r.note, createdAt: r.created_at });

export async function listRules(db: Db): Promise<Rule[]> {
  return (await db.prepare("SELECT * FROM rules ORDER BY created_at").all<RuleRow>()).results.map(view);
}

function regexOf(pattern: string): RegExp | null {
  const m = /^\/(.+)\/([i]?)$/.exec(pattern);
  if (!m) return null;
  return new RegExp(m[1], "i");
}

export async function addRule(db: Db, r: { kind?: string; pattern?: string; action?: string; botId?: string | null; note?: string }): Promise<Rule> {
  const kind = String(r.kind ?? "");
  const action = String(r.action ?? "");
  const pattern = String(r.pattern ?? "").trim();
  if (!["command", "host", "tool"].includes(kind)) bad("kind must be command, host or tool");
  if (!["block", "ask"].includes(action)) bad("action must be block or ask");
  if (!pattern || pattern.length > 500) bad("pattern required (up to 500 characters)");
  if (kind === "host" && !/^(\*\.)?[a-z0-9.-]+$/i.test(pattern)) bad("a host rule is a host name, or *.example.com");
  try {
    regexOf(pattern);
  } catch {
    bad("that /regex/ doesn't parse");
  }
  const row: RuleRow = { id: newId("rule"), kind: kind as RuleKind, pattern: kind === "host" ? pattern.toLowerCase() : pattern, action: action as RuleAction, bot_id: r.botId || null, note: r.note?.trim().slice(0, 200) || null, created_at: nowIso() };
  await db.prepare("INSERT INTO rules (id, kind, pattern, action, bot_id, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)").bind(row.id, row.kind, row.pattern, row.action, row.bot_id, row.note, row.created_at).run();
  return view(row);
}

export async function deleteRule(db: Db, id: string): Promise<boolean> {
  return (await db.prepare("DELETE FROM rules WHERE id = ?").bind(id).run()).meta.changes > 0;
}

export function ruleMatches(kind: RuleKind, pattern: string, subject: string): boolean {
  const re = regexOf(pattern);
  if (re) return re.test(subject);
  if (kind === "host") return hostMatches(pattern, subject);
  if (kind === "tool") {
    const glob = new RegExp("^" + pattern.split("*").map((p) => p.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*") + "$", "i");
    return glob.test(subject);
  }
  return subject.toLowerCase().includes(pattern.toLowerCase());
}

/** The strongest rule that matches (block beats ask), or null. */
export async function matchRule(db: Db, kind: RuleKind, subject: string, botId?: string): Promise<Rule | null> {
  const rows = (await db.prepare("SELECT * FROM rules WHERE kind = ? AND (bot_id IS NULL OR bot_id = ?)").bind(kind, botId ?? "").all<RuleRow>()).results;
  let hit: RuleRow | null = null;
  for (const r of rows) {
    let ok = false;
    try {
      ok = ruleMatches(kind, r.pattern, subject);
    } catch {
      ok = false;
    }
    if (ok && (!hit || r.action === "block")) hit = r;
    if (hit?.action === "block") break;
  }
  return hit ? view(hit) : null;
}

/** Tighten a policy decision with the rules: block denies, ask turns an allow into a question. */
export async function withRules(db: Db, decision: Decision, kind: RuleKind, subject: string, botId?: string): Promise<Decision> {
  if (decision.action === "deny") return decision;
  const r = await matchRule(db, kind, subject, botId);
  if (!r) return decision;
  if (r.action === "block") return { action: "deny", reason: `blocked by your rule "${r.pattern}"${r.note ? ` (${r.note})` : ""}` };
  // (a rule that says ask is the user saying "ask me": it also takes an already-flagged action away from any reviewer)
  return decision.action === "ask" ? { ...decision, always: true } : { action: "ask", reason: `your rule "${r.pattern}" asks first${r.note ? ` (${r.note})` : ""}`, always: true };
}
