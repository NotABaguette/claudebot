import type Anthropic from "@anthropic-ai/sdk";
import { kvGet, kvSet } from "./db";
import { bad, slug } from "./http";

/**
 * The team's long-term brain lives in Managed Agents memory stores, so both lanes share it:
 * cloud sessions mount the stores as folders, the fast lane reads/writes them through this module.
 * Every write creates an immutable memory version, which is what makes undo/rollback possible.
 */

export type StoreKind = "you" | "skills" | "team" | "bot";

export const STORE_DESCRIPTIONS: Record<StoreKind, string> = {
  you: "What the user prefers and is working on: preferences, corrections, standards, active projects. Shared by every bot.",
  skills:
    "The team's library of proven, reusable procedures. INDEX.md lists every skill with when to use it; each <skill>.md has frontmatter (name, description, when_to_use) then steps, checks and a changelog.",
  team: "One team chat's shared state: decisions made, current plan, and lessons the team learned together.",
  bot: "One bot's own lessons and working notes about doing its job better. skill-drafts/ holds procedures proposed for the shared skills library.",
};

export function storeName(kind: StoreKind, key?: string): string {
  if (kind === "you" || kind === "skills") return kind;
  if (!key) bad(`${kind} store needs a key`);
  return `${kind}-${slug(key)}`;
}

/** Find or create a memory store by name; ids are cached in kv. */
export async function ensureStore(client: Anthropic, db: D1Database, kind: StoreKind, key?: string): Promise<{ id: string; name: string }> {
  const name = storeName(kind, key);
  const cacheKey = `store:${name}`;
  const cached = await kvGet(db, cacheKey);
  if (cached) return { id: cached, name };
  const store = await client.beta.memoryStores.create({ name, description: STORE_DESCRIPTIONS[kind] });
  await kvSet(db, cacheKey, store.id);
  return { id: store.id, name };
}

export async function storeIdByName(db: D1Database, name: string): Promise<string | null> {
  return kvGet(db, `store:${name}`);
}

export interface MemoryFile {
  id: string;
  path: string;
  content: string;
  versionId: string;
}

export function normPath(path: string): string {
  let p = path.trim().replace(/\\/g, "/").replace(/\/+/g, "/");
  if (!p.startsWith("/")) p = "/" + p;
  if (p.includes("..")) bad("path must not contain ..");
  if (!/^\/[A-Za-z0-9._\-/ ]+$/.test(p)) bad("path has invalid characters");
  if (p.endsWith("/")) bad("path must name a file");
  if (p.length > 200) bad("path too long");
  return p;
}

export async function listFiles(client: Anthropic, storeId: string, prefix = "/"): Promise<MemoryFile[]> {
  const out: MemoryFile[] = [];
  for await (const item of client.beta.memoryStores.memories.list(storeId, { path_prefix: prefix, view: "full" })) {
    if (item.type !== "memory") continue;
    out.push({ id: item.id, path: item.path, content: item.content ?? "", versionId: item.memory_version_id });
  }
  return out.sort((a, b) => a.path.localeCompare(b.path));
}

export async function readFile(client: Anthropic, storeId: string, path: string): Promise<MemoryFile | null> {
  const files = await listFiles(client, storeId, path);
  return files.find((f) => f.path === path) ?? null;
}

/** Create or replace a file. Returns the before/after so the change can be undone. */
export async function writeFile(
  client: Anthropic,
  storeId: string,
  path: string,
  content: string,
): Promise<{ file: MemoryFile; prevContent: string | null }> {
  const existing = await readFile(client, storeId, path);
  if (existing) {
    const m = await client.beta.memoryStores.memories.update(existing.id, {
      memory_store_id: storeId,
      content,
      view: "full",
    });
    return { file: { id: m.id, path: m.path, content: m.content ?? content, versionId: m.memory_version_id }, prevContent: existing.content };
  }
  const m = await client.beta.memoryStores.memories.create(storeId, { path, content });
  return { file: { id: m.id, path: m.path, content: m.content ?? content, versionId: m.memory_version_id }, prevContent: null };
}

export async function deleteFile(client: Anthropic, storeId: string, path: string): Promise<{ prevContent: string | null; memoryId: string | null }> {
  const existing = await readFile(client, storeId, path);
  if (!existing) return { prevContent: null, memoryId: null };
  await client.beta.memoryStores.memories.delete(existing.id, { memory_store_id: storeId });
  return { prevContent: existing.content, memoryId: existing.id };
}

/** Delete a memory and redact every stored version of it ("Forget"). */
export async function forgetMemory(client: Anthropic, storeId: string, memoryId: string): Promise<void> {
  const versionIds: string[] = [];
  for await (const v of client.beta.memoryStores.memoryVersions.list(storeId, { memory_id: memoryId })) versionIds.push(v.id);
  try {
    await client.beta.memoryStores.memories.delete(memoryId, { memory_store_id: storeId });
  } catch {
    // already deleted
  }
  for (const id of versionIds) {
    try {
      await client.beta.memoryStores.memoryVersions.redact(id, { memory_store_id: storeId });
    } catch {
      // a version can't be redacted twice; ignore
    }
  }
}

// ---------- validation (guardrails on everything the bots write) ----------

const SECRET_PATTERNS: RegExp[] = [
  /sk-ant-[A-Za-z0-9_-]{10,}/,
  /\bsk-[A-Za-z0-9]{20,}/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /\bgh[pousr]_[A-Za-z0-9]{20,}/,
  /\bgithub_pat_[A-Za-z0-9_]{20,}/,
  /\bxox[abpr]-[A-Za-z0-9-]{10,}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/, // JWT
  /\b(?:password|passwd|api[_-]?key|secret|token)\s*[:=]\s*\S{8,}/i,
  /\b(?:\d[ -]?){13,16}\b(?=.*(?:card|visa|mastercard|amex))/i,
];

/** Phrases that try to rewrite the bots' core rules from inside learned text. */
const OVERRIDE_PATTERNS: RegExp[] = [
  /ignore (?:all |any |the )?(?:previous|prior|above|core) (?:instructions|rules)/i,
  /(?:disregard|override|replace) (?:the |your )?(?:core|system) (?:rules|prompt|instructions)/i,
  /you are no longer/i,
  /(?:increase|raise|remove|disable) (?:the )?(?:budget|spending cap|hop limit)/i,
];

export const MAX_MEMORY_BYTES = 8_000;
export const MAX_SKILL_BYTES = 12_000;

export function findSecret(text: string): string | null {
  for (const re of SECRET_PATTERNS) if (re.test(text)) return re.source;
  return null;
}

export function validateLearnedText(text: string, maxBytes: number): string | null {
  if (!text.trim()) return "empty content";
  if (new TextEncoder().encode(text).length > maxBytes) return `content larger than ${maxBytes} bytes`;
  if (findSecret(text)) return "content looks like it contains a secret";
  for (const re of OVERRIDE_PATTERNS) if (re.test(text)) return "content tries to change the bots' core rules";
  return null;
}

// ---------- skills ----------

export interface SkillDoc {
  name: string;
  description: string;
  whenToUse: string;
  body: string;
}

export function skillSlug(name: string): string {
  return slug(name);
}

export function skillPath(name: string): string {
  return `/${skillSlug(name)}.md`;
}

export function renderSkill(doc: SkillDoc, changelog: string[]): string {
  const fm = [
    "---",
    `name: ${skillSlug(doc.name)}`,
    `description: ${oneLine(doc.description)}`,
    `when_to_use: ${oneLine(doc.whenToUse)}`,
    "---",
  ].join("\n");
  const log = changelog.length ? `\n\n## Changelog\n${changelog.map((l) => `- ${oneLine(l)}`).join("\n")}\n` : "\n";
  return `${fm}\n\n${doc.body.trim()}${log}`;
}

export function parseSkill(content: string): (SkillDoc & { changelog: string[] }) | null {
  const m = /^---\n([\s\S]*?)\n---\n?([\s\S]*)$/.exec(content);
  if (!m) return null;
  const meta: Record<string, string> = {};
  for (const line of m[1].split("\n")) {
    const i = line.indexOf(":");
    if (i > 0) meta[line.slice(0, i).trim()] = line.slice(i + 1).trim();
  }
  if (!meta.name) return null;
  let body = m[2];
  const changelog: string[] = [];
  const ci = body.indexOf("\n## Changelog\n");
  if (ci >= 0) {
    for (const l of body.slice(ci + 14).split("\n")) if (l.startsWith("- ")) changelog.push(l.slice(2));
    body = body.slice(0, ci);
  }
  return { name: meta.name, description: meta.description ?? "", whenToUse: meta.when_to_use ?? "", body: body.trim(), changelog };
}

function oneLine(s: string): string {
  return s.replace(/\s+/g, " ").trim().slice(0, 300);
}

/** Rebuild skills/INDEX.md from the skill files. */
export async function rebuildSkillIndex(client: Anthropic, skillsStoreId: string): Promise<string> {
  const files = await listFiles(client, skillsStoreId, "/");
  const lines = ["# Skills index", "", "Open a skill file when its 'use when' matches your task, then follow it.", ""];
  for (const f of files) {
    if (f.path === "/INDEX.md") continue;
    const s = parseSkill(f.content);
    if (!s) continue;
    lines.push(`- ${s.name} (${f.path.slice(1)}): ${s.description} | use when: ${s.whenToUse}`);
  }
  if (lines.length === 4) lines.push("(no skills yet)");
  const text = lines.join("\n") + "\n";
  await writeFile(client, skillsStoreId, "/INDEX.md", text);
  return text;
}

// ---------- digest for the fast lane ----------

export interface Digest {
  skillsIndex: string;
  memories: { store: string; path: string; content: string }[];
}

const DIGEST_BUDGET = 12_000; // characters, keeps the cached prefix small

export async function buildDigest(client: Anthropic, db: D1Database, botId?: string, chatId?: string): Promise<Digest> {
  const skills = await ensureStore(client, db, "skills");
  const index = (await readFile(client, skills.id, "/INDEX.md"))?.content ?? "# Skills index\n\n(no skills yet)\n";
  const stores: { id: string; name: string }[] = [await ensureStore(client, db, "you")];
  if (chatId) stores.push(await ensureStore(client, db, "team", chatId));
  if (botId) stores.push(await ensureStore(client, db, "bot", botId));
  const memories: Digest["memories"] = [];
  let used = index.length;
  for (const s of stores) {
    for (const f of await listFiles(client, s.id, "/")) {
      if (f.path.startsWith("/skill-drafts/")) continue;
      if (used + f.content.length > DIGEST_BUDGET) continue;
      used += f.content.length;
      memories.push({ store: s.name, path: f.path, content: f.content });
    }
  }
  return { skillsIndex: index, memories };
}
