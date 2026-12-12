import { createHash, randomBytes } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { TERMINAL, getRun, lastReport, runItems, startRun } from "./agents.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { getChat } from "./db.ts";
import { HttpError, bad, notFound, nowIso } from "./http.ts";
import type { StoreMount } from "./machine.ts";
import { teamBox } from "./team.ts";
import { type CellChange, diffXlsx } from "./xlsxdiff.ts";

/**
 * Delegated office work ("Cowork" style). The owner hands a team a task; the team's ordinary background run
 * (agents.ts) works on the team's folder in the shared office folder (OFFICE_SHARED_DIR, mounted into Nextcloud
 * as "AI Workspace", one subfolder per team), which its machine sees at <memory root>/office. Watching is the
 * run's own live feed (/runs/:id/stream). What this module adds:
 *
 * - before the run starts, a snapshot of the folder (Forge's copy of every original);
 * - when the run has ended, a delivery: the run's report as the summary, the discrepancies the team listed
 *   (a JSON block at the end of its report), and the changed files with a cell-level before/after for .xlsx;
 * - Undo all: every file the task changed goes back to its snapshot, files it added are moved out of the folder
 *   (kept with the task), and a file someone edited after the delivery is left alone and named.
 *
 * Names starting with "_forge" (the team's audit log) and dot files are not part of a delivery.
 */

export const OFFICE_LIMITS = { maxFiles: 5000, maxBytes: 500 * 1024 * 1024, cellChanges: 500 };

const FOLDER = /^[\p{L}\p{N}][\p{L}\p{N} _.()-]{0,79}$/u;

export function sharedDir(ctx: Ctx): string | null {
  return ctx.env.OFFICE_SHARED_DIR || null;
}

function officeRoot(ctx: Ctx): string {
  return join(ctx.env.DATA_DIR, "office");
}

function teamsFile(ctx: Ctx): string {
  return join(officeRoot(ctx), "teams.json");
}

function teamFolders(ctx: Ctx): Record<string, string> {
  try {
    return JSON.parse(readFileSync(teamsFile(ctx), "utf8")) as Record<string, string>;
  } catch {
    return {};
  }
}

/** The team folder's mount for a team machine (team.ts), when this team has delegated work. */
export function officeMount(ctx: Ctx, chatId: string): StoreMount | null {
  const root = sharedDir(ctx);
  const folder = teamFolders(ctx)[chatId];
  if (!root || !folder || !FOLDER.test(folder)) return null;
  const hostDir = join(root, folder);
  return existsSync(hostDir) ? { name: "office", hostDir, readOnly: false } : null;
}

/** The team subfolders of the shared folder. */
export function listFolders(ctx: Ctx): string[] {
  const root = sharedDir(ctx);
  if (!root || !existsSync(root)) return [];
  return readdirSync(root, { withFileTypes: true })
    .filter((d) => d.isDirectory() && FOLDER.test(d.name))
    .map((d) => d.name)
    .sort();
}

// ---------- snapshots ----------

interface FileMark {
  sha: string;
  size: number;
}
type Manifest = Record<string, FileMark>;

const skipped = (name: string) => name.startsWith(".") || name.startsWith("_forge");

function sha256(file: string): string {
  return createHash("sha256").update(readFileSync(file)).digest("hex");
}

/** Every file in the folder (relative path -> hash), refusing folders too large to keep a copy of. */
export function manifest(dir: string): Manifest {
  const out: Manifest = {};
  let files = 0;
  let bytes = 0;
  const walk = (d: string) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      if (skipped(e.name)) continue;
      const full = join(d, e.name);
      if (e.isDirectory()) walk(full);
      else if (e.isFile()) {
        const size = statSync(full).size;
        if (++files > OFFICE_LIMITS.maxFiles || (bytes += size) > OFFICE_LIMITS.maxBytes) throw new HttpError(413, `the folder is too large to keep a copy of (at most ${OFFICE_LIMITS.maxFiles} files, ${OFFICE_LIMITS.maxBytes / 1024 / 1024} MB)`);
        out[relative(dir, full).split(sep).join("/")] = { sha: sha256(full), size };
      }
    }
  };
  walk(dir);
  return out;
}

export interface Discrepancy {
  issue: string;
  source?: string;
  page?: string | number;
  detail?: string;
}

export interface ChangedFile {
  path: string;
  change: "changed" | "added" | "removed";
  cells?: CellChange[];
  moreCells?: number;
  cellError?: string;
}

export interface Delivery {
  at: string;
  status: string;
  summary: string;
  discrepancies: Discrepancy[];
  files: ChangedFile[];
  after: Manifest;
}

export interface OfficeTask {
  runId: string;
  chatId: string;
  folder: string;
  task: string;
  createdAt: string;
  before: Manifest;
  delivery?: Delivery;
  undo?: { at: string; restored: string[]; moved: string[]; skipped: string[] };
}

function taskDir(ctx: Ctx, runId: string): string {
  if (!/^run_[\w-]+$/.test(runId)) notFound("no such task");
  return join(officeRoot(ctx), "tasks", runId);
}

function readTask(ctx: Ctx, runId: string): OfficeTask {
  try {
    return JSON.parse(readFileSync(join(taskDir(ctx, runId), "task.json"), "utf8")) as OfficeTask;
  } catch {
    notFound("no such task");
  }
}

function saveTask(ctx: Ctx, t: OfficeTask): void {
  writeFileSync(join(taskDir(ctx, t.runId), "task.json"), JSON.stringify(t));
}

/** Copy the folder's files into `dest` and return their manifest. */
export function snapshot(dir: string, dest: string): Manifest {
  const m = manifest(dir);
  for (const rel of Object.keys(m)) {
    const to = join(dest, ...rel.split("/"));
    mkdirSync(dirname(to), { recursive: true });
    copyFileSync(join(dir, ...rel.split("/")), to);
  }
  return m;
}

// ---------- the brief ----------

export function officeBrief(task: string, folder: string): string {
  return `You are doing delegated office work for the owner. Their task:

${task.trim()}

Your folder is ${folder} (the team's folder in the shared "AI Workspace"; people see it in Nextcloud). Work across every file in it that matters for the task: spreadsheets, ledgers, PDFs, other documents.

Tools on your machine: Python 3 with openpyxl for .xlsx (load without data_only to keep formulas when editing; with data_only=True to read the last calculated values); LibreOffice, if installed, recalculates a workbook: soffice --headless --convert-to xlsx --outdir <dir> <file>; pdftotext -layout <pdf> - for a PDF's text, and pdftoppm -png -r 110 -f N -l N <pdf> <prefix> to render page N as an image you can Read and look at when the text is not enough (scans, stamps, tables).

Rules:
- Never delete, rename or move an original. Work on a copy under /workspace/scratch, check it, and only then write the finished file back over the original in place. New files are fine.
- Keep formulas as formulas. Do not hard-code a number where the sheet had a formula.
- Keep an audit log: append one line per change to ${folder}/_forge_audit.log: time, file, sheet and range, what you changed, and why (the source document and page).
- As you work, say in one short line which file and range you are on and what you found, so the owner can follow.
- Never invent a figure. Where a document disagrees with the books, do not paper over it: list it.

End with your report: a short summary of what you did and what the owner should know, then, as the very last thing, a fenced json block listing every discrepancy you found (an empty list if none):
\`\`\`json
{"discrepancies":[{"issue":"what does not match","source":"file name","page":3,"detail":"figures on each side"}]}
\`\`\``;
}

// ---------- delegating ----------

export async function delegate(ctx: Ctx, input: { chatId?: string; folder?: string; task?: string }): Promise<{ runId: string; status: string }> {
  const root = sharedDir(ctx);
  if (!root) throw new HttpError(409, "Delegated office work is off: set FORGE_OFFICE_SHARED_DIR.");
  const chatId = String(input.chatId ?? "");
  const folder = String(input.folder ?? "").trim();
  const task = String(input.task ?? "").trim().slice(0, 20_000);
  if (!task) bad("task required");
  if (!FOLDER.test(folder)) bad("folder: a plain folder name (letters, digits, spaces, _ . ( ) -)");
  if (!(await getChat(ctx.db, chatId))) notFound("no such team");
  const dir = join(root, folder);
  mkdirSync(dir, { recursive: true });
  // the team's machine mounts this folder from now on (team.ts asks officeMount)
  mkdirSync(officeRoot(ctx), { recursive: true });
  writeFileSync(teamsFile(ctx), JSON.stringify({ ...teamFolders(ctx), [chatId]: folder }));
  const tmp = join(officeRoot(ctx), "tasks", `tmp-${randomBytes(6).toString("hex")}`);
  let before: Manifest;
  try {
    before = snapshot(dir, join(tmp, "before"));
  } catch (e) {
    rmSync(tmp, { recursive: true, force: true });
    throw e;
  }
  const { box } = await teamBox(ctx, chatId);
  let started: { runId: string; status: string };
  try {
    started = await startRun(ctx, { chatId, prompt: officeBrief(task, `${box.memoryRoot}/office`) }, "run", task.split("\n")[0].slice(0, 120));
  } catch (e) {
    rmSync(tmp, { recursive: true, force: true });
    throw e;
  }
  renameSync(tmp, taskDir(ctx, started.runId));
  saveTask(ctx, { runId: started.runId, chatId, folder, task, createdAt: nowIso(), before });
  await audit(ctx.db, { actor: "app", action: "office.delegate", target: started.runId, detail: { chat: chatId, folder } });
  return started;
}

// ---------- delivery ----------

/** The report's summary and the JSON block of discrepancies at its end. */
export function parseReport(report: string): { summary: string; discrepancies: Discrepancy[] } {
  const blocks = [...report.matchAll(/```json\s*([\s\S]*?)```/g)];
  const last = blocks.at(-1);
  if (!last) return { summary: report.trim(), discrepancies: [] };
  let discrepancies: Discrepancy[] = [];
  try {
    const parsed = JSON.parse(last[1]) as { discrepancies?: unknown };
    if (Array.isArray(parsed.discrepancies)) {
      discrepancies = parsed.discrepancies
        .filter((d): d is Record<string, unknown> => !!d && typeof d === "object")
        .slice(0, 200)
        .map((d) => ({
          issue: String(d.issue ?? "").slice(0, 1000),
          ...(d.source ? { source: String(d.source).slice(0, 300) } : {}),
          ...(typeof d.page === "number" || typeof d.page === "string" ? { page: typeof d.page === "number" ? d.page : d.page.slice(0, 20) } : {}),
          ...(d.detail ? { detail: String(d.detail).slice(0, 2000) } : {}),
        }));
    }
  } catch {
    return { summary: report.trim(), discrepancies: [] };
  }
  return { summary: (report.slice(0, last.index) + report.slice(last.index! + last[0].length)).trim(), discrepancies };
}

/** Compare the folder now with the snapshot. */
export function buildDelivery(ctx: Ctx, t: OfficeTask, status: string, report: string): Delivery {
  const root = sharedDir(ctx)!;
  const dir = join(root, t.folder);
  const after = manifest(dir);
  const files: ChangedFile[] = [];
  for (const [path, mark] of Object.entries(after)) {
    const was = t.before[path];
    if (was && was.sha === mark.sha) continue;
    const f: ChangedFile = { path, change: was ? "changed" : "added" };
    if (was && /\.xlsx$/i.test(path)) {
      try {
        const d = diffXlsx(join(taskDir(ctx, t.runId), "before", ...path.split("/")), join(dir, ...path.split("/")), OFFICE_LIMITS.cellChanges);
        f.cells = d.changes;
        if (d.more) f.moreCells = d.more;
      } catch (e) {
        f.cellError = String((e as Error).message ?? e);
      }
    }
    files.push(f);
  }
  for (const path of Object.keys(t.before)) if (!after[path]) files.push({ path, change: "removed" });
  files.sort((a, b) => (a.path < b.path ? -1 : 1));
  return { at: nowIso(), status, ...parseReport(report), files, after };
}

export interface TaskView extends Omit<OfficeTask, "before" | "delivery"> {
  status: string;
  title: string | null;
  delivery?: Omit<Delivery, "after">;
}

function view(t: OfficeTask, status: string, title: string | null): TaskView {
  const { before: _b, delivery, ...rest } = t;
  const { after: _a, ...d } = delivery ?? ({} as Delivery);
  return { ...rest, status, title, ...(delivery ? { delivery: d } : {}) };
}

/** A task, with its delivery once the run has ended (built the first time it is asked for). */
export async function getTask(ctx: Ctx, runId: string): Promise<TaskView> {
  const t = readTask(ctx, runId);
  const run = await getRun(ctx, runId);
  if (!t.delivery && TERMINAL.includes(run.status)) {
    t.delivery = buildDelivery(ctx, t, run.status, lastReport(await runItems(ctx, runId)));
    saveTask(ctx, t);
  }
  return view(t, run.status, run.title);
}

export async function listTasks(ctx: Ctx): Promise<TaskView[]> {
  const dir = join(officeRoot(ctx), "tasks");
  if (!existsSync(dir)) return [];
  const ids = readdirSync(dir).filter((n) => n.startsWith("run_"));
  const out: TaskView[] = [];
  for (const id of ids) {
    try {
      out.push(await getTask(ctx, id));
    } catch {
      // a task whose run is gone
    }
  }
  return out.sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1)).slice(0, 200);
}

/** Put every file the task changed back as it was before it. */
export async function undoTask(ctx: Ctx, runId: string): Promise<TaskView> {
  const t = readTask(ctx, runId);
  if (!t.delivery) throw new HttpError(409, "The task has not been delivered yet.");
  if (t.undo) throw new HttpError(409, "This task was already undone.");
  const dir = join(sharedDir(ctx)!, t.folder);
  const base = taskDir(ctx, runId);
  const restored: string[] = [];
  const moved: string[] = [];
  const skippedPaths: string[] = [];
  const now = (p: string) => {
    const full = join(dir, ...p.split("/"));
    return existsSync(full) ? sha256(full) : null;
  };
  for (const f of t.delivery.files) {
    const full = join(dir, ...f.path.split("/"));
    const expected = f.change === "removed" ? null : t.delivery.after[f.path]?.sha ?? null;
    // someone changed it after the delivery: their work is not overwritten
    if (now(f.path) !== expected) {
      skippedPaths.push(f.path);
      continue;
    }
    if (f.change === "added") {
      const to = join(base, "undone-added", ...f.path.split("/"));
      mkdirSync(dirname(to), { recursive: true });
      renameSync(full, to);
      moved.push(f.path);
    } else {
      mkdirSync(dirname(full), { recursive: true });
      copyFileSync(join(base, "before", ...f.path.split("/")), full);
      restored.push(f.path);
    }
  }
  t.undo = { at: nowIso(), restored, moved, skipped: skippedPaths };
  saveTask(ctx, t);
  await audit(ctx.db, { actor: "app", action: "office.undo", target: runId, detail: { restored: restored.length, moved: moved.length, skipped: skippedPaths.length } });
  const run = await getRun(ctx, runId);
  return view(t, run.status, run.title);
}
