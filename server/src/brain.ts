import { createHash } from "node:crypto";
import { chmodSync, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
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
    "The team's library of skills. INDEX.md lists every skill with when to use it; each skill is a folder with SKILL.md (frontmatter, then what to do) and the scripts and reference files it points to.",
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

export const MAX_MEMORY_BYTES = 16_000;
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
//
// A skill is a folder in the skills store: SKILL.md (frontmatter, then what to do), plus whatever it points to:
// scripts the bots run as they are, reference files read only when needed, and optionally mcp.json, a small tool
// server every bot can call. Packs installed from a repository sit under .packs/<id>/ as read-only reference
// copies; a learned skill with the same name takes their place.

export interface SkillDoc {
  name: string;
  description: string;
  whenToUse: string;
  body: string;
}

/** A skill's whole folder: relative path -> text content. Always has SKILL.md. */
export type SkillFiles = Record<string, string>;

export const SKILL_FILE = "SKILL.md";
export const SKILL_LOG = "CHANGELOG.md";
export const SKILL_SERVER = "mcp.json";
export const PACKS_DIR = ".packs";
/** The pack folder Forge installs its own read-only skills in: the team uses them but cannot change or replace them. */
export const FORGE_PACK = "forge";
export const MAX_SKILL_FILE_BYTES = 64_000;
export const MAX_SKILL_TOTAL_BYTES = 256_000;
export const MAX_SKILL_FILES = 40;

export function skillSlug(name: string): string {
  return slug(name);
}

export function skillPath(name: string): string {
  return `/${skillSlug(name)}/${SKILL_FILE}`;
}

export function renderSkill(doc: SkillDoc): string {
  const fm = ["---", `name: ${skillSlug(doc.name)}`, `description: ${oneLine(doc.description)}`];
  if (doc.whenToUse.trim()) fm.push(`when_to_use: ${oneLine(doc.whenToUse)}`);
  fm.push("---");
  return `${fm.join("\n")}\n\n${doc.body.trim()}\n`;
}

export function parseSkill(content: string): (SkillDoc & { changelog: string[] }) | null {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(content);
  if (!m) return null;
  const meta: Record<string, string> = {};
  let key = "";
  for (const line of m[1].split(/\r?\n/)) {
    const kv = /^([A-Za-z_][\w-]*):\s*(.*)$/.exec(line);
    if (kv) {
      key = kv[1];
      // a YAML block scalar (description: >-) continues on the indented lines below
      meta[key] = /^[>|][+-]?$/.test(kv[2].trim()) ? "" : unquote(kv[2].trim());
    } else if (key && /^\s+\S/.test(line)) meta[key] = `${meta[key]} ${line.trim()}`.trim();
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

function unquote(s: string): string {
  return (s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'")) ? s.slice(1, -1) : s;
}

function oneLine(s: string): string {
  return s.replace(/\s+/g, " ").trim().slice(0, 400);
}

export interface SkillInfo {
  name: string;
  description: string;
  whenToUse: string;
  /** The folder inside the skills store, e.g. "deploy-site" or ".packs/pack_1/pdf". */
  dir: string;
  origin: "learned" | "pack";
  packId?: string;
  /** Every other file in the folder. */
  files: string[];
  hasScripts: boolean;
  hasServer: boolean;
}

const SKILLS = "skills";

function skillFilesOnDisk(base: string): string[] {
  return walk(base)
    .map((p) => p.slice(1))
    .filter((p) => !p.split("/").some((seg) => seg.startsWith(".")));
}

function infoAt(brain: Brain, dir: string, origin: SkillInfo["origin"], packId?: string): SkillInfo | null {
  const base = join(brain.dir(SKILLS), dir);
  let text: string;
  try {
    if (!lstatSync(join(base, SKILL_FILE)).isFile()) return null;
    text = readFileSync(join(base, SKILL_FILE), "utf8");
  } catch {
    return null;
  }
  const doc = parseSkill(text);
  if (!doc) return null;
  const files = skillFilesOnDisk(base).filter((f) => f !== SKILL_FILE && f !== SKILL_LOG).slice(0, 200);
  return {
    name: dir.split("/").at(-1)!,
    description: oneLine(doc.description),
    whenToUse: oneLine(doc.whenToUse),
    dir,
    origin,
    packId,
    files,
    hasScripts: files.some((f) => /\.(py|sh|js|mjs|ts|rb|pl)$/.test(f)),
    hasServer: files.includes(SKILL_SERVER),
  };
}

function subdirs(path: string): string[] {
  try {
    return readdirSync(path).filter((n) => {
      const st = lstatSync(join(path, n));
      return st.isDirectory() && !st.isSymbolicLink();
    });
  } catch {
    return [];
  }
}

/**
 * Every skill bots can use: Forge's own read-only skills first (nothing can stand in for them), then learned
 * ones, then other pack skills a learned one doesn't replace.
 */
export function listSkills(brain: Brain): SkillInfo[] {
  const root = brain.dir(SKILLS);
  mkdirSync(root, { recursive: true });
  const out: SkillInfo[] = [];
  const seen = new Set<string>();
  for (const d of subdirs(join(root, PACKS_DIR, FORGE_PACK)).sort()) {
    const s = infoAt(brain, `${PACKS_DIR}/${FORGE_PACK}/${d}`, "pack", FORGE_PACK);
    if (s) (out.push(s), seen.add(s.name));
  }
  for (const d of subdirs(root).sort()) {
    if (d.startsWith(".")) continue;
    const s = infoAt(brain, d, "learned");
    if (s && !seen.has(s.name)) (out.push(s), seen.add(s.name));
  }
  for (const pack of subdirs(join(root, PACKS_DIR)).sort()) {
    for (const d of subdirs(join(root, PACKS_DIR, pack)).sort()) {
      if (seen.has(d)) continue;
      const s = infoAt(brain, `${PACKS_DIR}/${pack}/${d}`, "pack", pack);
      if (s) (out.push(s), seen.add(s.name));
    }
  }
  return out;
}

export function findSkill(brain: Brain, name: string): SkillInfo | null {
  const n = skillSlug(name.replace(/\.md$/, ""));
  return listSkills(brain).find((s) => s.name === n) ?? null;
}

/** Whether this name is one of Forge's own read-only skills, which no learned skill may replace. */
export function isForgeSkill(brain: Brain, name: string): boolean {
  return existsSync(join(brain.dir(SKILLS), PACKS_DIR, FORGE_PACK, skillSlug(name), SKILL_FILE));
}

/** One file of a skill as text (null when missing, binary or outside the folder). */
export function readSkillFile(brain: Brain, skill: SkillInfo, file = SKILL_FILE, maxBytes = 200_000): string | null {
  if (!/^[A-Za-z0-9._\-]+(\/[A-Za-z0-9._\-]+)*$/.test(file) || file.split("/").some((seg) => seg.startsWith("."))) return null;
  const base = join(brain.dir(SKILLS), skill.dir);
  const full = join(base, file);
  try {
    const rel = relative(realpathSync(base), realpathSync(full));
    if (rel.startsWith("..") || rel.startsWith(sep)) return null;
    if (!lstatSync(full).isFile()) return null;
    const buf = readFileSync(full);
    if (buf.includes(0)) return null;
    const text = buf.toString("utf8");
    return text.length > maxBytes ? `${text.slice(0, maxBytes)}\n[… ${text.length - maxBytes} more characters; read the file on the machine for the rest]` : text;
  } catch {
    return null;
  }
}

/** A skill's folder as text files (binary and oversized files are left out). */
export function readSkillFiles(brain: Brain, dir: string): SkillFiles | null {
  const base = join(brain.dir(SKILLS), dir);
  const files: SkillFiles = {};
  for (const rel of skillFilesOnDisk(base)) {
    try {
      const buf = readFileSync(join(base, rel));
      if (buf.length > MAX_SKILL_FILE_BYTES || buf.includes(0)) continue;
      files[rel] = buf.toString("utf8");
    } catch {
      // unreadable: left out
    }
  }
  return files[SKILL_FILE] ? files : null;
}

/** The identity of a skill's content: changes whenever a file other than the changelog does. */
export function skillVersion(files: SkillFiles): string {
  const h = createHash("sha256");
  for (const path of Object.keys(files).sort()) {
    if (path === SKILL_LOG) continue;
    h.update(path).update("\0").update(createHash("sha256").update(files[path]).digest("hex")).update("\0");
  }
  return `sv_${h.digest("hex").slice(0, 20)}`;
}

/** Keep a copy of this folder so it can be restored later. Returns its version. */
export async function saveSnapshot(brain: Brain, name: string, files: SkillFiles): Promise<string> {
  const version = skillVersion(files);
  await brain.db.prepare("INSERT OR IGNORE INTO skill_snapshots (version_id, skill, files_json, created_at) VALUES (?, ?, ?, ?)").bind(version, skillSlug(name), JSON.stringify(files), nowIso()).run();
  return version;
}

export async function getSnapshot(brain: Brain, versionId: string): Promise<SkillFiles | null> {
  const r = await brain.db.prepare("SELECT files_json FROM skill_snapshots WHERE version_id = ?").bind(versionId).first<{ files_json: string }>();
  if (r) return JSON.parse(r.files_json) as SkillFiles;
  // a version from before skills were folders: the one file it had
  const old = versionId.startsWith("memver_") ? await getVersion(brain, versionId) : null;
  const doc = old?.content ? parseSkill(old.content) : null;
  return doc ? { [SKILL_FILE]: renderSkill(doc), ...(doc.changelog.length ? { [SKILL_LOG]: renderLog(doc.changelog) } : {}) } : null;
}

export function renderLog(lines: string[]): string {
  return `# Changelog\n\n${lines.map((l) => `- ${l.replace(/\s+/g, " ").trim().slice(0, 300)}`).join("\n")}\n`;
}

export function parseLog(text: string | undefined): string[] {
  return (text ?? "").split("\n").filter((l) => l.startsWith("- ")).map((l) => l.slice(2));
}

/** Replace a learned skill's folder with exactly these files. Refuses a name Forge ships read-only. */
export function writeSkillFolder(brain: Brain, name: string, files: SkillFiles): void {
  if (isForgeSkill(brain, name)) throw new Error(`${skillSlug(name)} is one of Forge's built-in, read-only skills and can't be replaced`);
  writeFolder(join(brain.dir(SKILLS), skillSlug(name)), files);
}

/** Replace one of Forge's own read-only skills (skills/.packs/forge/<name>/) with exactly these files. */
export function writeForgeSkill(brain: Brain, name: string, files: SkillFiles): void {
  writeFolder(join(brain.dir(SKILLS), PACKS_DIR, FORGE_PACK, skillSlug(name)), files);
}

function writeFolder(base: string, files: SkillFiles): void {
  rmSync(base, { recursive: true, force: true });
  for (const [rel, content] of Object.entries(files)) {
    const full = join(base, rel);
    mkdirSync(dirname(full), { recursive: true });
    writeFileSync(full, content, "utf8");
    // scripts stay runnable from the read-only mount
    if (/\.(py|sh|js|mjs|rb|pl)$/.test(rel) || content.startsWith("#!")) chmodSync(full, 0o755);
  }
}

export function removeSkillFolder(brain: Brain, name: string): void {
  rmSync(join(brain.dir(SKILLS), skillSlug(name)), { recursive: true, force: true });
}

/** What a skill's tool server runs: mcp.json in its folder. */
export function parseSkillServer(text: string | undefined): { command: string; args: string[] } | string | null {
  if (text === undefined) return null;
  let j: unknown;
  try {
    j = JSON.parse(text);
  } catch {
    return `${SKILL_SERVER} is not valid JSON`;
  }
  const o = j as { command?: unknown; args?: unknown };
  if (!o || typeof o.command !== "string" || !o.command.trim()) return `${SKILL_SERVER} needs "command" (and optional "args"), like {"command": "python3", "args": ["server.py"]}`;
  if (o.args !== undefined && !(Array.isArray(o.args) && o.args.every((a) => typeof a === "string"))) return `${SKILL_SERVER}: "args" must be a list of strings`;
  if (Object.keys(o).some((k) => k !== "command" && k !== "args")) return `${SKILL_SERVER} takes only "command" and "args" (no env: secrets never go in a skill)`;
  return { command: o.command.trim(), args: (o.args as string[] | undefined) ?? [] };
}

/** Why this folder can't be a skill, or null when it can. Every reason names what to fix. */
export function validateSkillFiles(name: string, files: SkillFiles): string | null {
  const paths = Object.keys(files);
  const md = files[SKILL_FILE];
  if (!md) return `${SKILL_FILE} is missing`;
  const doc = parseSkill(md);
  if (!doc) return `${SKILL_FILE} must start with frontmatter: ---, name, description, ---`;
  if (skillSlug(doc.name) !== skillSlug(name)) return `the frontmatter name (${doc.name}) must match the folder name (${skillSlug(name)})`;
  if (!doc.description.trim()) return "the description is empty: say what the skill does and when to use it";
  if (!doc.body.trim()) return `${SKILL_FILE} has no body`;
  if (paths.length > MAX_SKILL_FILES) return `too many files (${paths.length}; at most ${MAX_SKILL_FILES})`;
  let total = 0;
  for (const p of paths) {
    if (!/^[A-Za-z0-9._\-]+(\/[A-Za-z0-9._\-]+){0,3}$/.test(p) || p.split("/").some((seg) => seg.startsWith(".") || seg === "")) return `bad file path ${p}: letters, digits, . _ - and up to three folders deep`;
    const bytes = Buffer.byteLength(files[p]);
    total += bytes;
    if (bytes > MAX_SKILL_FILE_BYTES) return `${p} is ${bytes} bytes; at most ${MAX_SKILL_FILE_BYTES} per file`;
    if (files[p].includes("\0")) return `${p} is not a text file`;
    if (findSecret(files[p])) return `${p} looks like it contains a secret`;
  }
  if (total > MAX_SKILL_TOTAL_BYTES) return `the skill is ${total} bytes in all; at most ${MAX_SKILL_TOTAL_BYTES}`;
  const problem = validateLearnedText(md, MAX_SKILL_BYTES);
  if (problem) return `${SKILL_FILE}: ${problem}${problem.startsWith("content larger") ? " (move detail into reference files next to it)" : ""}`;
  for (const p of paths) if (p.endsWith(".md") && p !== SKILL_FILE) for (const re of OVERRIDE_PATTERNS) if (re.test(files[p])) return `${p} tries to change the bots' core rules`;
  const server = parseSkillServer(files[SKILL_SERVER]);
  if (typeof server === "string") return server;
  return null;
}

/** Skills written before they were folders (skills/<name>.md) move into their own folder, keeping their record. */
export async function migrateLegacySkills(brain: Brain): Promise<number> {
  const root = brain.dir(SKILLS);
  let names: string[];
  try {
    names = readdirSync(root).filter((n) => n.endsWith(".md") && n !== "INDEX.md" && n !== "README.md");
  } catch {
    return 0;
  }
  let moved = 0;
  for (const file of names) {
    let text: string;
    try {
      if (!lstatSync(join(root, file)).isFile()) continue;
      text = readFileSync(join(root, file), "utf8");
    } catch {
      continue;
    }
    const doc = parseSkill(text);
    if (!doc) continue;
    const name = file.slice(0, -3);
    const files: SkillFiles = { [SKILL_FILE]: renderSkill({ ...doc, name }) };
    if (doc.changelog.length) files[SKILL_LOG] = renderLog(doc.changelog);
    const old = await latestVersion(brain, SKILLS, `/${file}`);
    writeSkillFolder(brain, name, files);
    rmSync(join(root, file), { force: true });
    const version = await saveSnapshot(brain, name, files);
    if (old && old.content === text) {
      await brain.db.prepare("UPDATE OR IGNORE skill_stats SET version_id = ? WHERE skill = ? AND version_id = ?").bind(version, name, old.id).run();
      await brain.db.prepare("UPDATE OR IGNORE skill_uses SET version_id = ? WHERE skill = ? AND version_id = ?").bind(version, name, old.id).run();
    }
    moved++;
  }
  return moved;
}

const INDEX_LINE = 360;

/** Rebuild skills/INDEX.md: one line per skill, so a bot can tell which one fits before opening any. */
export async function rebuildSkillIndex(brain: Brain): Promise<string> {
  await migrateLegacySkills(brain);
  const lines = [
    "# Skills index",
    "",
    "Each skill is a folder next to this file. Open its SKILL.md when the description fits your task; it may point to scripts you can run as they are and to reference files to read when needed.",
    "",
  ];
  const skills = listSkills(brain);
  for (const s of skills) {
    const extras = [s.whenToUse ? `use when: ${s.whenToUse}` : "", s.hasScripts ? "has scripts" : "", s.hasServer ? `tools: mcp__${serverName(s.name)}__*` : "", s.origin === "pack" ? "installed (read-only)" : ""].filter(Boolean);
    lines.push(`- ${s.name} (${s.dir}/${SKILL_FILE}): ${[s.description, ...extras].join(" | ")}`.slice(0, INDEX_LINE));
  }
  if (!skills.length) lines.push("(no skills yet)");
  const text = lines.join("\n") + "\n";
  const path = join(brain.dir(SKILLS), "INDEX.md");
  let current = "";
  try {
    current = readFileSync(path, "utf8");
  } catch {
    // first index
  }
  if (current !== text) writeFileSync(path, text, "utf8");
  return text;
}

/** The skills a command or path refers to (bots open them as files on the machine), by folder name. */
export function skillsInText(text: string, memoryRoots: string[] = ["/mnt/memory"]): string[] {
  const out = new Set<string>();
  for (const root of new Set(memoryRoots)) {
    let from = 0;
    const needle = `${root}/skills/`;
    for (;;) {
      const i = text.indexOf(needle, from);
      if (i < 0) break;
      from = i + needle.length;
      const m = /^(?:\.packs\/[A-Za-z0-9_-]+\/)?([a-z0-9][a-z0-9-]*)\//.exec(text.slice(from, from + 200));
      if (m) out.add(m[1]);
    }
  }
  return [...out];
}

/** What a skill's content is right now, for its usage record (null when there is no such skill). */
export function currentSkillVersion(brain: Brain, name: string): string | null {
  const s = findSkill(brain, name);
  const files = s ? readSkillFiles(brain, s.dir) : null;
  return files ? skillVersion(files) : null;
}

/** The connection name of a skill's tool server: its tools are mcp__<this>__<tool>. */
export function serverName(skill: string): string {
  const n = skillSlug(skill).replace(/-/g, "_").replace(/^[^a-z]+/, "").slice(0, 31);
  return n || "skill";
}

// ---------- digest for the fast lane ----------

/**
 * Where a memory file lives, as bots address it:
 *  - user: what the user prefers, shared by every bot on every team;
 *  - shared: one team's shared memory and working state, read and written by every bot on it;
 *  - mine: one bot's own notebook.
 */
export type MemoryScope = "user" | "shared" | "mine";

export const TEAM_CHARTER = "/charter.md";

export interface Digest {
  skillsIndex: string;
  memories: { store: string; scope: MemoryScope; path: string; content: string }[];
  /** Files that didn't fit in the digest: named, so a bot can read them when it needs them. */
  more: { store: string; scope: MemoryScope; path: string; bytes: number; about: string }[];
}

const DIGEST_BUDGET = 12_000; // characters, keeps the cached prefix small

export async function buildDigest(brain: Brain, botId?: string, chatId?: string): Promise<Digest> {
  const skills = await ensureStore(brain, "skills");
  const index = (await readFile(brain, skills.id, "/INDEX.md"))?.content ?? (await rebuildSkillIndex(brain));
  // the team's shared store first: its working agreement and state are what every member acts on
  const stores: { id: string; name: string; scope: MemoryScope }[] = [];
  if (chatId) stores.push({ ...(await ensureStore(brain, "team", chatId)), scope: "shared" });
  stores.push({ ...(await ensureStore(brain, "you")), scope: "user" });
  if (botId) stores.push({ ...(await ensureStore(brain, "bot", botId)), scope: "mine" });
  const memories: Digest["memories"] = [];
  const more: Digest["more"] = [];
  let used = index.length;
  for (const s of stores) {
    const files = (await listFiles(brain, s.id, "/")).filter((f) => !f.path.startsWith("/skill-drafts/") && !f.path.startsWith("/log/"));
    files.sort((a, b) => Number(b.path === TEAM_CHARTER) - Number(a.path === TEAM_CHARTER) || a.path.localeCompare(b.path));
    for (const f of files) {
      if (used + f.content.length > DIGEST_BUDGET) {
        more.push({ store: s.name, scope: s.scope, path: f.path, bytes: Buffer.byteLength(f.content), about: (f.content.split("\n").find((l) => l.trim()) ?? "").replace(/^#+\s*/, "").slice(0, 100) });
        continue;
      }
      used += f.content.length;
      memories.push({ store: s.name, scope: s.scope, path: f.path, content: f.content });
    }
  }
  return { skillsIndex: index, memories, more };
}
