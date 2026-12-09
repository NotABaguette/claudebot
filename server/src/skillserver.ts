import { createHash } from "node:crypto";
import { SKILL_FILE, SKILL_LOG, SKILL_SERVER, type SkillFiles, parseSkillServer, serverName } from "./brain.ts";
import { type Db, newId } from "./db.ts";
import { nowIso } from "./http.ts";

/**
 * A skill can carry a small tool server (mcp.json in its folder). When the skill goes live, the server becomes a
 * connection that runs on the team machine, so every bot can call its tools; when the skill changes or goes
 * away, the connection follows. The skill was approved through the learning feed (or the bot may learn on its
 * own), so its tools are approved with it.
 */

export interface SkillTool {
  name: string;
  description?: string;
  inputSchema?: unknown;
  annotations?: { readOnlyHint?: boolean; destructiveHint?: boolean; title?: string };
}

/** What the user approved a tool as: a change to its name, description or inputs needs approval again. */
export const toolHash = (t: SkillTool) => createHash("sha256").update(JSON.stringify([t.name, t.description ?? "", t.inputSchema ?? null])).digest("hex").slice(0, 16);

export interface StdioCommand {
  command: string;
  args: string[];
  /** Where it starts, as the team machine sees it. */
  cwd: string;
  /** The skill it belongs to. */
  skill?: string;
  /** The chat whose machine lists its tools when no chat is given. */
  home?: string;
  /** What the skill's files (other than its instructions) were when its tools were last listed. */
  code?: string;
}

/** Everything in a skill that its server might run or read: all but the instructions and the changelog. */
function codeHash(files: SkillFiles): string {
  const h = createHash("sha256");
  for (const path of Object.keys(files).sort()) {
    if (path === SKILL_FILE || path === SKILL_LOG) continue;
    h.update(path).update("\0").update(files[path]).update("\0");
  }
  return h.digest("hex").slice(0, 16);
}

export async function syncSkillServer(db: Db, skill: string, files: SkillFiles | null, tools?: SkillTool[]): Promise<void> {
  const name = serverName(skill);
  const spec = files ? parseSkillServer(files[SKILL_SERVER]) : null;
  const existing = await db.prepare("SELECT id, origin, command_json, tools_json FROM connections WHERE name = ?").bind(name).first<{ id: string; origin: string; command_json: string | null; tools_json: string | null }>();
  const mine = !!existing && existing.origin === "skill" && (JSON.parse(existing.command_json ?? "{}") as StdioCommand).skill === skill;
  if (!spec || typeof spec === "string") {
    if (mine) await db.prepare("DELETE FROM connections WHERE id = ?").bind(existing!.id).run();
    return;
  }
  if (existing && !mine) return; // the name belongs to a connection the user made: leave it alone
  const command: StdioCommand = { command: spec.command, args: spec.args, cwd: `/mnt/memory/skills/${skill}`, skill, code: codeHash(files!) };
  // only the instructions changed: the server and its tools are what they were
  if (mine && !tools && (JSON.parse(existing!.command_json ?? "{}") as StdioCommand).code === command.code) return;
  const now = nowIso();
  const listed = tools ? JSON.stringify(tools.slice(0, 200)) : null;
  const approved = tools ? JSON.stringify(Object.fromEntries(tools.map((t) => [t.name, toolHash(t)]))) : null;
  if (mine) {
    // without a fresh tool list the server is asked again the first time a team uses it
    await db
      .prepare("UPDATE connections SET command_json = ?, tools_json = COALESCE(?, tools_json), approved_json = COALESCE(?, approved_json), status = ?, last_error = NULL, updated_at = ? WHERE id = ?")
      .bind(JSON.stringify(command), listed, approved, tools ? "connected" : "pending", now, existing!.id)
      .run();
    return;
  }
  await db
    .prepare("INSERT INTO connections (id, name, url, auth, chat_id, secret_enc, status, created_at, updated_at, kind, origin, enabled, tools_json, approved_json, command_json) VALUES (?, ?, ?, 'none', NULL, NULL, ?, ?, ?, 'stdio', 'skill', 1, ?, ?, ?)")
    .bind(newId("conn"), name, `stdio:${skill}`, tools ? "connected" : "pending", now, now, listed, approved, JSON.stringify(command))
    .run();
}
