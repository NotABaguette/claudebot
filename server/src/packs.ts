import { chmodSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import { dirname, join } from "node:path";
import { gunzipSync } from "node:zlib";
import { checkPublicUrl } from "./addresses.ts";
import { audit } from "./audit.ts";
import { PACKS_DIR, SKILL_FILE, listSkills, parseSkill, rebuildSkillIndex, skillSlug } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { newId } from "./db.ts";
import { HttpError, bad, notFound, nowIso } from "./http.ts";
import { publicLookup } from "./websearch.ts";

/**
 * Skill packs: skills written elsewhere, installed from a repository. Any repository with SKILL.md folders works
 * (Anthropic's skills repository, a Claude Code plugin or marketplace, your own). The server downloads the
 * archive, lists the skills it finds, and keeps the ones the user picks as read-only reference copies under
 * skills/.packs/<pack>/<skill>/. Bots see them in the skills index like any other skill. A learned skill with the
 * same name takes an installed one's place, which is how the team makes its own version of one.
 *
 * A pack's instructions are read by the bots, so installing one is a decision the user makes after seeing what is
 * in it. MCP servers a pack mentions (.mcp.json) are only listed: the user adds the ones they want as connections.
 */

export interface PackSkill {
  name: string;
  description: string;
  /** Where it is in the repository. */
  path: string;
  files: number;
}

export interface PackServer {
  name: string;
  kind: "remote" | "stdio";
  url?: string;
  command?: string;
  /** Why it can't simply be added, when it can't. */
  note?: string;
}

export interface PackPreview {
  name: string;
  url: string;
  commit?: string;
  skills: PackSkill[];
  servers: PackServer[];
}

export interface PackView extends PackPreview {
  id: string;
  /** Installed skills a learned skill of the same name has replaced. */
  replaced: string[];
  createdAt: string;
  updatedAt: string;
}

export interface PackInput {
  url: string;
  /** Names to install; all of them when left out. */
  skills?: string[];
}

interface Row {
  id: string;
  name: string;
  url: string;
  commit_sha: string | null;
  skills_json: string;
  servers_json: string | null;
  created_at: string;
  updated_at: string;
}

const MAX_ARCHIVE = 40_000_000;
const MAX_UNPACKED = 120_000_000;
const MAX_FILE = 5_000_000;
const MAX_SKILL_FILES = 400;
const MAX_SKILLS = 300;

/** Tests serve archives from 127.0.0.1 and stand in for GitHub. */
let test: { allowPrivate?: boolean; github?: string } = {};
export function setPackTestOptions(o: typeof test | null): void {
  test = o ?? {};
}

// ---------- where the archive is ----------

interface Source {
  name: string;
  archive: string;
  /** Only this folder of the repository. */
  subpath: string;
}

export function parseSource(raw: string): Source {
  let u: URL;
  try {
    u = new URL(String(raw ?? "").trim());
  } catch {
    bad("that isn't a URL. Paste a GitHub repository link, like https://github.com/anthropics/skills");
  }
  if (/\.(tar\.gz|tgz)$/.test(u.pathname)) return { name: u.pathname.split("/").at(-1)!.replace(/\.(tar\.gz|tgz)$/, ""), archive: u.href, subpath: "" };
  if (u.hostname !== "github.com" && u.hostname !== "www.github.com") bad("only GitHub repository links (or a direct .tar.gz link) can be installed");
  const parts = u.pathname.split("/").filter(Boolean);
  if (parts.length < 2) bad("that link has no repository in it: use https://github.com/<owner>/<repository>");
  const [owner, repoRaw, kind, ref, ...rest] = parts;
  const repo = repoRaw.replace(/\.git$/, "");
  if (!/^[\w.-]+$/.test(owner) || !/^[\w.-]+$/.test(repo)) bad("that doesn't look like a GitHub repository");
  const subpath = kind === "tree" || kind === "blob" ? rest.join("/").replace(/\/?SKILL\.md$/, "") : "";
  const at = (kind === "tree" || kind === "blob") && ref ? ref : "HEAD";
  if (!/^[\w.\-]+$/.test(at)) bad("that branch name can't be used");
  return { name: `${owner}/${repo}${subpath ? `/${subpath}` : ""}`, archive: `${test.github ?? "https://codeload.github.com"}/${owner}/${repo}/tar.gz/${at}`, subpath };
}

function download(url: string, max: number, hops = 0): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const send = u.protocol === "https:" ? httpsRequest : httpRequest;
    const req = send(u, { method: "GET", ...(test.allowPrivate ? {} : { lookup: publicLookup }), signal: AbortSignal.timeout(120_000), headers: { "user-agent": "Forge", accept: "application/gzip, */*" } }, (res) => {
      const status = res.statusCode ?? 0;
      if (status >= 300 && status < 400 && res.headers.location) {
        res.resume();
        if (hops >= 5) return reject(new Error("too many redirects"));
        const next = new URL(res.headers.location, url).href;
        checkPublicUrl(next, { allowPrivate: test.allowPrivate })
          .then(() => download(next, max, hops + 1))
          .then(resolve, reject);
        return;
      }
      if (status !== 200) {
        res.resume();
        return reject(new Error(status === 404 ? "nothing there (is the repository public, and the branch name right?)" : `the download answered HTTP ${status}`));
      }
      const chunks: Buffer[] = [];
      let size = 0;
      res.on("data", (c: Buffer) => {
        size += c.length;
        if (size > max) {
          res.destroy();
          reject(new Error(`the archive is larger than ${Math.round(max / 1_000_000)} MB`));
        } else chunks.push(c);
      });
      res.on("end", () => resolve(Buffer.concat(chunks)));
      res.on("error", reject);
    });
    req.on("error", reject);
    req.end();
  });
}

// ---------- reading the archive ----------

const field = (h: Buffer, from: number, len: number) => {
  const end = h.indexOf(0, from);
  return h.toString("utf8", from, end >= from && end < from + len ? end : from + len);
};

/** pax records look like "<length> key=value\n". */
function paxValue(data: Buffer, key: string): string | null {
  let off = 0;
  while (off < data.length) {
    const sp = data.indexOf(32, off);
    if (sp < 0) break;
    const len = Number(data.toString("utf8", off, sp));
    if (!len) break;
    const rec = data.toString("utf8", sp + 1, off + len - 1);
    const eq = rec.indexOf("=");
    if (eq > 0 && rec.slice(0, eq) === key) return rec.slice(eq + 1);
    off += len;
  }
  return null;
}

/** The regular files of a tar archive, with paths made safe; links, devices and anything that climbs out are dropped. */
export function untar(buf: Buffer): { files: Map<string, Buffer>; commit?: string } {
  const files = new Map<string, Buffer>();
  let commit: string | undefined;
  let off = 0;
  let long: string | null = null;
  let total = 0;
  while (off + 512 <= buf.length) {
    const h = buf.subarray(off, off + 512);
    if (h.every((b) => b === 0)) break;
    const size = parseInt(field(h, 124, 12).trim() || "0", 8) || 0;
    const type = String.fromCharCode(h[156] || 48);
    const data = buf.subarray(off + 512, off + 512 + size);
    off += 512 + Math.ceil(size / 512) * 512;
    if (type === "L") {
      long = data.toString("utf8").replace(/\0+$/, "");
      continue;
    }
    if (type === "x") {
      long = paxValue(data, "path") ?? long;
      continue;
    }
    if (type === "g") {
      commit ??= paxValue(data, "comment") ?? undefined;
      continue;
    }
    const prefix = field(h, 345, 155);
    const name = long ?? (prefix ? `${prefix}/${field(h, 0, 100)}` : field(h, 0, 100));
    long = null;
    if (type !== "0") continue; // only regular files
    const path = name.replace(/\\/g, "/").replace(/^\.?\/+/, "");
    if (!path || path.split("/").some((seg) => seg === ".." || seg === "")) continue;
    if (size > MAX_FILE) continue;
    total += size;
    if (total > MAX_UNPACKED) throw new Error("the archive is too large once unpacked");
    files.set(path, Buffer.from(data));
  }
  return { files, commit };
}

interface Found extends PackPreview {
  /** Each skill's files, relative to its own folder. */
  contents: Map<string, Map<string, Buffer>>;
}

async function fetchPack(url: string): Promise<Found> {
  const src = parseSource(url);
  await checkPublicUrl(src.archive, { allowPrivate: test.allowPrivate }).catch((e) => bad((e as Error).message));
  let tar: Buffer;
  try {
    tar = gunzipSync(await download(src.archive, MAX_ARCHIVE), { maxOutputLength: MAX_UNPACKED });
  } catch (e) {
    throw new HttpError(502, `Couldn't download ${src.name}: ${(e as Error).message}`);
  }
  const { files, commit } = untar(tar);
  // GitHub wraps everything in one folder (<repository>-<commit>/)
  const tops = new Set([...files.keys()].map((p) => p.split("/")[0]));
  const strip = tops.size === 1 && [...files.keys()].every((p) => p.includes("/")) ? `${[...tops][0]}/` : "";
  const within = src.subpath ? `${src.subpath.replace(/\/+$/, "")}/` : "";
  const tree = new Map<string, Buffer>();
  for (const [p, data] of files) {
    const rel = p.slice(strip.length);
    if (within && !rel.startsWith(within) && rel !== `${within}${SKILL_FILE}`) continue;
    tree.set(rel, data);
  }

  const skillDirs = [...tree.keys()].filter((p) => p === SKILL_FILE || p.endsWith(`/${SKILL_FILE}`)).map((p) => p.slice(0, -SKILL_FILE.length)).sort((a, b) => a.length - b.length);
  const skills: PackSkill[] = [];
  const contents = new Map<string, Map<string, Buffer>>();
  for (const dir of skillDirs) {
    if (skills.length >= MAX_SKILLS) break;
    const doc = parseSkill(tree.get(`${dir}${SKILL_FILE}`)!.toString("utf8"));
    if (!doc) continue;
    const fallback = dir.replace(/\/$/, "").split("/").at(-1) || src.name.split("/").at(-1)!;
    const name = skillSlug(doc.name || fallback);
    if (contents.has(name)) continue; // the same name twice in one repository: the shallower folder wins
    const inside = new Map<string, Buffer>();
    for (const [p, data] of tree) {
      if (!p.startsWith(dir)) continue;
      const rel = p.slice(dir.length);
      // a skill nested inside another one is its own skill, not part of this one
      if (skillDirs.some((d) => d !== dir && d.startsWith(dir) && p.startsWith(d))) continue;
      if (!/^[A-Za-z0-9._\- ]+(\/[A-Za-z0-9._\- ]+)*$/.test(rel) || rel.split("/").some((seg) => seg.startsWith("."))) continue;
      if (inside.size >= MAX_SKILL_FILES) break;
      inside.set(rel, data);
    }
    contents.set(name, inside);
    skills.push({ name, description: (doc.description || doc.body.split("\n")[0] || "").replace(/\s+/g, " ").slice(0, 400), path: dir.replace(/\/$/, "") || ".", files: inside.size });
  }

  const servers: PackServer[] = [];
  for (const [p, data] of tree) {
    if (!(p === ".mcp.json" || p.endsWith("/.mcp.json")) || servers.length >= 30) continue;
    let j: unknown;
    try {
      j = JSON.parse(data.toString("utf8"));
    } catch {
      continue;
    }
    const map = ((j as { mcpServers?: unknown }).mcpServers ?? j) as Record<string, { url?: string; command?: string; args?: string[]; env?: Record<string, string>; type?: string }>;
    for (const [rawName, s] of Object.entries(map ?? {})) {
      if (!s || typeof s !== "object") continue;
      const name = rawName.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "").slice(0, 31) || "server";
      if (typeof s.url === "string") servers.push({ name, kind: "remote", url: s.url });
      else if (typeof s.command === "string") {
        const command = [s.command, ...(Array.isArray(s.args) ? s.args : [])].join(" ");
        const needs = Object.keys(s.env ?? {});
        const note = /\$\{?CLAUDE_PLUGIN_ROOT/.test(command) ? "It runs files from the plugin itself, which isn't supported yet." : needs.length ? `It expects ${needs.join(", ")}: servers on the team machine get no keys, so it may not work.` : undefined;
        servers.push({ name, kind: "stdio", command, note });
      }
    }
  }
  skills.sort((a, b) => a.name.localeCompare(b.name));
  return { name: src.name, url: String(url).trim(), commit, skills, servers, contents };
}

// ---------- preview, install, update, remove ----------

export async function previewPack(_ctx: Ctx, url: string): Promise<PackPreview> {
  const { contents: _c, ...preview } = await fetchPack(url);
  if (!preview.skills.length) bad(`No skills found in ${preview.name}: a skill is a folder with a SKILL.md file.`);
  return preview;
}

const row = async (ctx: Ctx, id: string): Promise<Row> => {
  const r = await ctx.db.prepare("SELECT * FROM packs WHERE id = ?").bind(id).first<Row>();
  if (!r) notFound("no such pack");
  return r;
};

function view(ctx: Ctx, r: Row): PackView {
  const live = new Set(listSkills(ctx.brain).filter((s) => s.packId === r.id).map((s) => s.name));
  const skills = JSON.parse(r.skills_json) as PackSkill[];
  return { id: r.id, name: r.name, url: r.url, commit: r.commit_sha ?? undefined, skills, servers: r.servers_json ? (JSON.parse(r.servers_json) as PackServer[]) : [], replaced: skills.map((s) => s.name).filter((n) => !live.has(n)), createdAt: r.created_at, updatedAt: r.updated_at };
}

export async function listPacks(ctx: Ctx): Promise<PackView[]> {
  return (await ctx.db.prepare("SELECT * FROM packs ORDER BY name").all<Row>()).results.map((r) => view(ctx, r));
}

function writePack(ctx: Ctx, id: string, found: Found, names: string[]): PackSkill[] {
  const base = join(ctx.brain.dir("skills"), PACKS_DIR, id);
  rmSync(base, { recursive: true, force: true });
  const done: PackSkill[] = [];
  for (const s of found.skills) {
    if (!names.includes(s.name)) continue;
    for (const [rel, data] of found.contents.get(s.name)!) {
      const full = join(base, s.name, rel);
      mkdirSync(dirname(full), { recursive: true });
      writeFileSync(full, data);
      if (/\.(py|sh|js|mjs|rb|pl)$/.test(rel) || data.subarray(0, 2).toString() === "#!") chmodSync(full, 0o755);
    }
    done.push(s);
  }
  return done;
}

export async function installPack(ctx: Ctx, input: PackInput): Promise<{ pack: PackView; skipped: string[] }> {
  const found = await fetchPack(input.url);
  if (!found.skills.length) bad(`No skills found in ${found.name}: a skill is a folder with a SKILL.md file.`);
  if (await ctx.db.prepare("SELECT 1 FROM packs WHERE url = ?").bind(found.url).first()) throw new HttpError(409, `${found.name} is already installed: update it instead`);
  const wanted = input.skills?.length ? found.skills.filter((s) => input.skills!.includes(s.name)).map((s) => s.name) : found.skills.map((s) => s.name);
  if (!wanted.length) bad("none of those skills are in this repository");
  // a skill another pack already provides isn't installed twice
  const taken = new Set(listSkills(ctx.brain).filter((s) => s.origin === "pack").map((s) => s.name));
  const names = wanted.filter((n) => !taken.has(n));
  const skipped = wanted.filter((n) => taken.has(n));
  if (!names.length) bad(`Every skill picked is already installed from another pack (${skipped.join(", ")}).`);
  const id = newId("pack");
  const installed = writePack(ctx, id, found, names);
  const now = nowIso();
  await ctx.db
    .prepare("INSERT INTO packs (id, name, url, commit_sha, skills_json, servers_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    .bind(id, found.name, found.url, found.commit ?? null, JSON.stringify(installed), JSON.stringify(found.servers), now, now)
    .run();
  await rebuildSkillIndex(ctx.brain);
  await audit(ctx.db, { actor: "app", action: "pack.install", target: found.name, detail: { skills: installed.map((s) => s.name), commit: found.commit } });
  return { pack: view(ctx, await row(ctx, id)), skipped };
}

/** Fetch the repository again and replace the installed copies (the same skills as before). */
export async function updatePack(ctx: Ctx, id: string): Promise<PackView> {
  const r = await row(ctx, id);
  const found = await fetchPack(r.url);
  const had = (JSON.parse(r.skills_json) as PackSkill[]).map((s) => s.name);
  const installed = writePack(ctx, id, found, had);
  if (!installed.length) bad(`${r.name} no longer has any of the installed skills. Remove the pack instead.`);
  await ctx.db.prepare("UPDATE packs SET commit_sha = ?, skills_json = ?, servers_json = ?, updated_at = ? WHERE id = ?").bind(found.commit ?? null, JSON.stringify(installed), JSON.stringify(found.servers), nowIso(), id).run();
  await rebuildSkillIndex(ctx.brain);
  await audit(ctx.db, { actor: "app", action: "pack.update", target: r.name, detail: { commit: found.commit } });
  return view(ctx, await row(ctx, id));
}

export async function removePack(ctx: Ctx, id: string): Promise<void> {
  const r = await row(ctx, id);
  rmSync(join(ctx.brain.dir("skills"), PACKS_DIR, id), { recursive: true, force: true });
  await ctx.db.prepare("DELETE FROM packs WHERE id = ?").bind(id).run();
  await rebuildSkillIndex(ctx.brain);
  await audit(ctx.db, { actor: "app", action: "pack.remove", target: r.name });
}
