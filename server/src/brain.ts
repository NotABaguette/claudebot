import { createHash } from "node:crypto";
import { lstatSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { type Db, kvGet, kvSet, newId } from "./db.ts";
import { bad, nowIso, slug } from "./http.ts";

/**
 * The team's long-term brain: plain folders on the server's disk (DATA_DIR/brain/<store>/...),
 * so team containers can mount them at /mnt/memory and the fast lane reads them through this module.
 * Every write is also kept as an immutable version in SQLite, which is what makes undo, rollback
 * and "forget" possible, and lets us see what bots changed during a run.
 */

export type StoreKind = "you" | "skills" | "team" | "bot";

export const STORE_DESCRIPTIONS: Record<StoreKind, string> = {
  you: "What the user prefers and is working on: preferences, corrections, standards, active projects. Shared by every bot.",
  skills:
    "The team's library of proven, reusable procedures. INDEX.md lists every skill with when to use it; each <skill>.md has frontmatter (name, description, when_to_use) then steps, checks and a changelog.",
  team: "One team chat's shared state: decisions made, current plan, and lessons the team learned together.",
  bot: "One bot's own lessons and working notes about doing its job better. skill-drafts/ holds procedures proposed for the shared skills library.",
};

export class Brain {
  readonly root: string;
  readonly db: Db;
  constructor(root: string, db: Db) {
    this.root = root;
    this.db = db;
    mkdirSync(root, { recursive: true });
  }
  dir(store: string): string {
    if (!/^[a-z0-9-]+$/.test(store)) bad(`bad store name ${store}`);
    return join(this.root, store);
  }
}

export function storeName(kind: StoreKind, key?: string): string {
  if (kind === "you" || kind === "skills") return kind;
  if (!key) bad(`${kind} store needs a key`);
  return `${kind}-${slug(key)}`;
}

/** Find or create a store folder. The store id is its name. */
export async function ensureStore(brain: Brain, kind: StoreKind, key?: string): Promise<{ id: string; name: string }> {
  const name = storeName(kind, key);
  mkdirSync(brain.dir(name), { recursive: true });
  if (!(await kvGet(brain.db, `store:${name}`))) await kvSet(brain.db, `store:${name}`, name);
  return { id: name, name };
}

export async function storeIdByName(db: Db, name: string): Promise<string | null> {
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

export function memoryId(store: string, path: string): string {
  return "mem_" + createHash("sha256").update(`${store}:${path}`).digest("hex").slice(0, 24);
}

const MAX_FILE_READ = 256_000;

/** Absolute path of a file inside a store, refusing anything that escapes it (symlinks included). */
function filePath(brain: Brain, store: string, path: string): string {
  const base = brain.dir(store);
  const full = join(base, normPath(path).slice(1));
  // the deepest existing ancestor must resolve inside the store
  let probe = full;
  for (;;) {
    try {
      const real = realpathSync(probe);
      const rel = relative(realpathSync(base), real);
      if (rel.startsWith("..") || rel.startsWith(sep)) bad("path escapes the store");
      break;
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e;
      if (probe === base) break;
      probe = dirname(probe);
    }
  }
  return full;
}

function readDisk(brain: Brain, store: string, path: string): string | null {
  const full = filePath(brain, store, path);
  try {
    const st = lstatSync(full);
    if (!st.isFile() || st.size > MAX_FILE_READ) return null;
    return readFileSync(full, "utf8");
  } catch {
    return null;
  }
}

interface VersionRow {
  id: string;
  store: string;
  path: string;
  memory_id: string;
  operation: "created" | "modified" | "deleted";
  content: string | null;
  redacted: number;
  created_at: string;
}

async function latestVersion(brain: Brain, store: string, path: string): Promise<VersionRow | null> {
  return brain.db
    .prepare("SELECT * FROM memory_versions WHERE store = ? AND path = ? ORDER BY rowid DESC LIMIT 1")
    .bind(store, path)
    .first<VersionRow>();
}

async function addVersion(brain: Brain, store: string, path: string, operation: VersionRow["operation"], content: string | null): Promise<string> {
  const id = newId("memver");
  await brain.db
    .prepare("INSERT INTO memory_versions (id, store, path, memory_id, operation, content, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)")
    .bind(id, store, path, memoryId(store, path), operation, content, nowIso())
    .run();
  return id;
}

export async function getVersion(brain: Brain, versionId: string): Promise<VersionRow | null> {
  return brain.db.prepare("SELECT * FROM memory_versions WHERE id = ?").bind(versionId).first<VersionRow>();
}

/** Walk a store folder (regular files only; symlinks are ignored). */
function walk(base: string, sub = ""): string[] {
  let entries: string[];
  try {
    entries = readdirSync(join(base, sub));
  } catch {
    return [];
  }
  const out: string[] = [];
  for (const name of entries) {
    const rel = sub ? `${sub}/${name}` : name;
    const st = lstatSync(join(base, rel));
    if (st.isSymbolicLink()) continue;
    if (st.isDirectory()) out.push(...walk(base, rel));
    else if (st.isFile()) out.push("/" + rel);
  }
  return out;
}

export async function listFiles(brain: Brain, storeId: string, prefix = "/"): Promise<MemoryFile[]> {
  const out: MemoryFile[] = [];
  for (const path of walk(brain.dir(storeId))) {
    if (!path.startsWith(prefix)) continue;
    let p: string;
    try {
      p = normPath(path);
    } catch {
      continue; // names the bots made that we don't serve
    }
    const content = readDisk(brain, storeId, p);
    if (content === null) continue;
    const v = await latestVersion(brain, storeId, p);
    out.push({ id: memoryId(storeId, p), path: p, content, versionId: v && v.content === content ? v.id : "unsynced" });
  }
  return out.sort((a, b) => a.path.localeCompare(b.path));
}

export async function readFile(brain: Brain, storeId: string, path: string): Promise<MemoryFile | null> {
  const p = normPath(path);
  const content = readDisk(brain, storeId, p);
  if (content === null) return null;
  const v = await latestVersion(brain, storeId, p);
  return { id: memoryId(storeId, p), path: p, content, versionId: v && v.content === content ? v.id : "unsynced" };
}

/** Create or replace a file. Returns the before/after so the change can be undone. */
export async function writeFile(brain: Brain, storeId: string, path: string, content: string): Promise<{ file: MemoryFile; prevContent: string | null }> {
  const p = normPath(path);
  const full = filePath(brain, storeId, p);
  const prevContent = readDisk(brain, storeId, p);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, content, "utf8");
  const versionId = await addVersion(brain, storeId, p, prevContent === null ? "created" : "modified", content);
  return { file: { id: memoryId(storeId, p), path: p, content, versionId }, prevContent };
}

export async function deleteFile(brain: Brain, storeId: string, path: string): Promise<{ prevContent: string | null; memoryId: string | null }> {
  const p = normPath(path);
  const prevContent = readDisk(brain, storeId, p);
  if (prevContent === null) return { prevContent: null, memoryId: null };
  rmSync(filePath(brain, storeId, p), { force: true });
  await addVersion(brain, storeId, p, "deleted", null);
  return { prevContent, memoryId: memoryId(storeId, p) };
}

/** Delete a memory and redact every stored version of it ("Forget"). */
export async function forgetMemory(brain: Brain, storeId: string, memId: string): Promise<void> {
  const row = await brain.db.prepare("SELECT path FROM memory_versions WHERE memory_id = ? LIMIT 1").bind(memId).first<{ path: string }>();
  if (row) rmSync(filePath(brain, storeId, row.path), { force: true });
  await brain.db.prepare("UPDATE memory_versions SET content = NULL, redacted = 1 WHERE memory_id = ?").bind(memId).run();
}

export interface DiskChange {
  path: string;
  memoryId: string;
  versionId: string;
  operation: "created" | "modified" | "deleted";
  content: string | null;
  prevContent: string | null;
}

/**
 * Record what changed on disk since the last recorded version (bots write the folders directly
 * during cloud runs and terminal sessions). Each change becomes a new version.
 */
export async function syncStore(brain: Brain, storeId: string): Promise<DiskChange[]> {
  const changes: DiskChange[] = [];
  const seen = new Set<string>();
  for (const f of await listFiles(brain, storeId, "/")) {
    seen.add(f.path);
    if (f.versionId !== "unsynced") continue;
    const prev = await latestVersion(brain, storeId, f.path);
    const prevContent = prev && prev.operation !== "deleted" ? prev.content : null;
    const operation = prevContent === null ? "created" : "modified";
    const versionId = await addVersion(brain, storeId, f.path, operation, f.content);
    changes.push({ path: f.path, memoryId: f.id, versionId, operation, content: f.content, prevContent });
  }
  const live = (
    await brain.db
      .prepare(
        `SELECT v.* FROM memory_versions v JOIN (SELECT path, MAX(rowid) AS r FROM memory_versions WHERE store = ? GROUP BY path) m ON v.rowid = m.r`,
      )
      .bind(storeId)
      .all<VersionRow>()
  ).results;
  for (const v of live) {
    if (v.operation === "deleted" || seen.has(v.path)) continue;
    const versionId = await addVersion(brain, storeId, v.path, "deleted", null);
    changes.push({ path: v.path, memoryId: v.memory_id, versionId, operation: "deleted", content: null, prevContent: v.content });
  }
  return changes;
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
export async function rebuildSkillIndex(brain: Brain, skillsStoreId: string): Promise<string> {
  const files = await listFiles(brain, skillsStoreId, "/");
  const lines = ["# Skills index", "", "Open a skill file when its 'use when' matches your task, then follow it.", ""];
  for (const f of files) {
    if (f.path === "/INDEX.md") continue;
    const s = parseSkill(f.content);
    if (!s) continue;
    lines.push(`- ${s.name} (${f.path.slice(1)}): ${s.description} | use when: ${s.whenToUse}`);
  }
  if (lines.length === 4) lines.push("(no skills yet)");
  const text = lines.join("\n") + "\n";
  await writeFile(brain, skillsStoreId, "/INDEX.md", text);
  return text;
}

// ---------- digest for the fast lane ----------

export interface Digest {
  skillsIndex: string;
  memories: { store: string; path: string; content: string }[];
}

const DIGEST_BUDGET = 12_000; // characters, keeps the cached prefix small

export async function buildDigest(brain: Brain, botId?: string, chatId?: string): Promise<Digest> {
  const skills = await ensureStore(brain, "skills");
  const index = (await readFile(brain, skills.id, "/INDEX.md"))?.content ?? "# Skills index\n\n(no skills yet)\n";
  const stores: { id: string; name: string }[] = [await ensureStore(brain, "you")];
  if (chatId) stores.push(await ensureStore(brain, "team", chatId));
  if (botId) stores.push(await ensureStore(brain, "bot", botId));
  const memories: Digest["memories"] = [];
  let used = index.length;
  for (const s of stores) {
    for (const f of await listFiles(brain, s.id, "/")) {
      if (f.path.startsWith("/skill-drafts/")) continue;
      if (used + f.content.length > DIGEST_BUDGET) continue;
      used += f.content.length;
      memories.push({ store: s.name, path: f.path, content: f.content });
    }
  }
  return { skillsIndex: index, memories };
}
