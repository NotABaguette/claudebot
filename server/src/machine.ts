import { type ChildProcess, execFile, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, chmodSync, closeSync, constants as fsConstants, copyFileSync, existsSync, lstatSync, mkdirSync, openSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, symlinkSync, writeFileSync, writeSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { promisify } from "node:util";
import { newId } from "./db.ts";
import { HttpError, bad, slug } from "./http.ts";

const run = promisify(execFile);

/**
 * The team machine: every team chat gets its own long-lived workspace.
 * - docker runtime: container forge-team-<chat> (image forge-workspace), /workspace bind-mounted from
 *   DATA_DIR/teams/<chat>, the team's memory folders at /mnt/memory (skills read-only).
 * - local runtime: commands run directly in DATA_DIR/teams/<chat> (Macs without Docker, tests).
 * Bots never see the server's secrets: no API key, no Docker socket, no app token inside.
 */

export interface StoreMount {
  name: string; // store name, e.g. "you", "skills", "team-abc", "bot-xyz"
  hostDir: string;
  readOnly: boolean;
}

export interface TeamBox {
  chatId: string;
  name: string; // container name (docker) or folder name (local)
  hostDir: string; // the workspace on the server's disk
  workspaceRoot: string; // how commands see the workspace
  memoryRoot: string; // how commands see the memory folders
}

export interface ExecOptions {
  timeoutS?: number;
  background?: boolean;
  env?: Record<string, string>;
  signal?: AbortSignal;
  onOutput?: (stream: "stdout" | "stderr", data: string) => void;
}

export interface ExecResult {
  code: number | null;
  timedOut: boolean;
  logPath: string; // as the bots see it
  truncated: boolean;
  background?: boolean;
}

export interface PtyCommand {
  file: string;
  args: string[];
  cwd: string;
  env: Record<string, string>;
}

export interface Runtime {
  kind: "docker" | "local";
  ensureTeam(chatId: string, mounts: StoreMount[]): Promise<TeamBox>;
  /** Run a shell command (bash -lc) in the team workspace. */
  shell(box: TeamBox, command: string, opts: ExecOptions): Promise<ExecResult>;
  /** Start a long-lived process in the team workspace with pipes (used for agent runs). */
  spawnIn(box: TeamBox, file: string, args: string[], opts: { cwd?: string; env: Record<string, string> }): ChildProcess;
  /** The interactive shell the terminal attaches to (tmux keeps it alive across reconnects). */
  ptyCommand(box: TeamBox): PtyCommand;
  /** Where to reach a server a bot started on `port`. */
  previewTarget(box: TeamBox, port: number): Promise<{ host: string; port: number }>;
  /** Where the agent binary lives as the workspace sees it. */
  agentBinary(hostBinary: string): string;
  reset(chatId: string): Promise<void>;
  status(): Promise<Record<string, unknown>>;
}

export const MAX_STREAMED_OUTPUT = 1_000_000; // bytes sent to the app per command; the log keeps everything
const TMUX_OR_BASH = "command -v tmux >/dev/null 2>&1 && exec tmux new-session -A -s main || exec bash -l";

function teamSlug(chatId: string): string {
  // stable, short and unique even when two ids slug alike
  return `${slug(chatId).slice(0, 24)}-${createHash("sha256").update(chatId).digest("hex").slice(0, 6)}`;
}

function streamChild(child: ChildProcess, logFile: string, opts: ExecOptions, timeoutS: number): Promise<{ code: number | null; timedOut: boolean; truncated: boolean }> {
  return new Promise((resolve) => {
    let sent = 0;
    let truncated = false;
    let timedOut = false;
    const onData = (stream: "stdout" | "stderr") => (buf: Buffer) => {
      appendFileSync(logFile, buf);
      if (sent < MAX_STREAMED_OUTPUT) {
        const text = buf.toString("utf8");
        sent += buf.length;
        opts.onOutput?.(stream, text);
      } else truncated = true;
    };
    child.stdout?.on("data", onData("stdout"));
    child.stderr?.on("data", onData("stderr"));
    const kill = () => {
      try {
        if (child.pid) process.kill(-child.pid, "SIGKILL");
      } catch {
        child.kill("SIGKILL");
      }
    };
    const timer = setTimeout(() => {
      timedOut = true;
      kill();
    }, timeoutS * 1000 + 2000);
    opts.signal?.addEventListener("abort", kill, { once: true });
    child.on("error", (e) => {
      appendFileSync(logFile, `\n[forge] could not start: ${e.message}\n`);
      opts.onOutput?.("stderr", `could not start: ${e.message}\n`);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code: timedOut ? 124 : code, timedOut, truncated });
    });
  });
}

function clampTimeout(t?: number): number {
  return Math.min(Math.max(Math.floor(t ?? 120), 1), 3600);
}

// ---------------------------------------------------------------------------------------------

export class LocalRuntime implements Runtime {
  kind = "local" as const;
  private dataDir: string;
  constructor(dataDir: string) {
    this.dataDir = dataDir;
  }

  async ensureTeam(chatId: string, mounts: StoreMount[]): Promise<TeamBox> {
    const name = teamSlug(chatId);
    const hostDir = join(this.dataDir, "teams", name);
    const memoryRoot = join(this.dataDir, "team-memory", name);
    mkdirSync(join(hostDir, ".forge", "logs"), { recursive: true });
    rmSync(memoryRoot, { recursive: true, force: true });
    mkdirSync(memoryRoot, { recursive: true });
    for (const m of mounts) symlinkSync(m.hostDir, join(memoryRoot, m.name));
    return { chatId, name, hostDir, workspaceRoot: hostDir, memoryRoot };
  }

  async shell(box: TeamBox, command: string, opts: ExecOptions): Promise<ExecResult> {
    const id = newId("cmd");
    const logFile = join(box.hostDir, ".forge", "logs", `${id}.log`);
    mkdirSync(dirname(logFile), { recursive: true });
    writeFileSync(logFile, "");
    const env = { ...minimalEnv(), HOME: box.hostDir, FORGE_WORKSPACE: box.hostDir, FORGE_MEMORY: box.memoryRoot, ...opts.env };
    if (opts.background) {
      const bg = spawn("bash", ["-lc", `(${command}) >> ${JSON.stringify(logFile)} 2>&1`], { cwd: box.hostDir, env, detached: true, stdio: "ignore" });
      bg.unref();
      return { code: 0, timedOut: false, logPath: logFile, truncated: false, background: true };
    }
    const timeoutS = clampTimeout(opts.timeoutS);
    const child = spawn("bash", ["-lc", command], { cwd: box.hostDir, env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
    const r = await streamChild(child, logFile, opts, timeoutS);
    return { ...r, logPath: logFile };
  }

  spawnIn(box: TeamBox, file: string, args: string[], opts: { cwd?: string; env: Record<string, string> }): ChildProcess {
    return spawn(file, args, { cwd: opts.cwd ?? box.hostDir, env: { ...minimalEnv(), ...opts.env }, stdio: ["pipe", "pipe", "pipe"] });
  }

  ptyCommand(box: TeamBox): PtyCommand {
    return { file: "bash", args: ["-lc", TMUX_OR_BASH.replace("-s main", `-s forge-${box.name}`)], cwd: box.hostDir, env: { ...minimalEnv(), TERM: "xterm-256color", HOME: box.hostDir } };
  }

  async previewTarget(_box: TeamBox, port: number) {
    return { host: "127.0.0.1", port };
  }

  agentBinary(hostBinary: string): string {
    return hostBinary;
  }

  async reset(chatId: string): Promise<void> {
    void chatId; // nothing to recreate: the folder is the machine
  }

  async status() {
    return { runtime: "local", ok: true };
  }
}

// ---------------------------------------------------------------------------------------------

export interface DockerOptions {
  dataDir: string;
  image: string;
  agentBinDir: string; // host folder holding the `claude` binary, mounted read-only at /opt/forge/bin
  memory?: string; // e.g. "4g"
  cpus?: string; // e.g. "2"
  docker?: string; // docker CLI path
}

export const NETWORK = "forge";

/**
 * Put the agent binary where team machines keep seeing it, and return that folder.
 *
 * Containers mount the folder that holds the binary. It ships inside the server's packages, and an update
 * reinstalls those, which deletes that folder and makes a new one: a container started before the update is left
 * with an empty mount, and every run in it dies at once ("exited with code 127"). So the binary gets a folder of
 * its own in the data directory. A new version is moved into place inside that folder; the folder itself is never
 * replaced, so running containers see the new binary.
 */
export function stageAgentBinary(source: string, dir: string): string {
  const src = statSync(source);
  let version = "";
  try {
    version = String((JSON.parse(readFileSync(join(dirname(source), "package.json"), "utf8")) as { version?: string }).version ?? "");
  } catch {
    // a binary set by hand has no package next to it: its size and time identify it
  }
  // (a reinstall gives the same version a new file time, so the time only counts when there is no version)
  const stamp = version ? `${version}:${src.size}` : `:${src.size}:${Math.round(src.mtimeMs)}`;
  mkdirSync(dir, { recursive: true });
  const target = join(dir, "claude");
  const stampFile = join(dir, ".source");
  const have = existsSync(stampFile) ? readFileSync(stampFile, "utf8") : "";
  if (have === stamp && existsSync(target) && statSync(target).size === src.size) return dir;
  const tmp = join(dir, `.claude.${process.pid}.tmp`);
  copyFileSync(source, tmp);
  chmodSync(tmp, 0o755);
  renameSync(tmp, target);
  writeFileSync(stampFile, stamp);
  return dir;
}

export class DockerRuntime implements Runtime {
  kind = "docker" as const;
  private docker: string;
  private ready = new Map<string, string>(); // chat -> mount hash
  private o: DockerOptions;
  constructor(o: DockerOptions) {
    this.o = o;
    this.docker = o.docker ?? "docker";
  }

  private async dk(args: string[], timeoutMs = 120_000): Promise<string> {
    const { stdout } = await run(this.docker, args, { timeout: timeoutMs, maxBuffer: 10_000_000 });
    return stdout.trim();
  }

  async ensureNetwork(): Promise<string> {
    try {
      await this.dk(["network", "inspect", NETWORK]);
    } catch {
      await this.dk(["network", "create", NETWORK]);
    }
    return this.dk(["network", "inspect", NETWORK, "-f", "{{(index .IPAM.Config 0).Gateway}}"]);
  }

  async ensureTeam(chatId: string, mounts: StoreMount[]): Promise<TeamBox> {
    const name = `forge-team-${teamSlug(chatId)}`;
    const hostDir = join(this.o.dataDir, "teams", teamSlug(chatId));
    mkdirSync(join(hostDir, ".forge", "logs"), { recursive: true });
    const box: TeamBox = { chatId, name, hostDir, workspaceRoot: "/workspace", memoryRoot: "/mnt/memory" };
    const volumes = [`${hostDir}:/workspace`, ...mounts.map((m) => `${m.hostDir}:/mnt/memory/${m.name}${m.readOnly ? ":ro" : ""}`), `${this.o.agentBinDir}:/opt/forge/bin:ro`];
    const hash = createHash("sha256").update(JSON.stringify([this.o.image, volumes, this.o.memory, this.o.cpus])).digest("hex").slice(0, 16);
    if (this.ready.get(chatId) === hash) return box;

    let state = "";
    try {
      state = await this.dk(["inspect", "-f", '{{.State.Running}} {{index .Config.Labels "forge.mounts"}}', name]);
    } catch {
      state = "missing";
    }
    const [running, label] = state.split(" ");
    // a machine whose mounts changed (members, or where the agent binary lives) is recreated: the workspace stays on disk
    let stale = state !== "missing" && label !== hash;
    if (state !== "missing" && !stale && running === "true") {
      // and so is one that can no longer see the agent binary (its folder was replaced under it): no run could start there
      stale = !(await this.dk(["exec", name, "test", "-x", this.agentBinary()], 20_000).then(
        () => true,
        (e: { code?: unknown }) => e.code !== 1, // only "no such file" counts; a docker hiccup is not a reason to rebuild
      ));
      if (stale) console.warn(`team machine ${name} lost the agent binary: recreating it`);
    }
    if (stale) await this.dk(["rm", "-f", name]);
    if (state === "missing" || stale) {
      if (!(await this.hasImage())) {
        throw new HttpError(503, "The team machine image isn't built yet. A fresh install builds it last (a few minutes); if it failed, run an update to retry.");
      }
      await this.ensureNetwork();
      const args = ["run", "-d", "--name", name, "--hostname", teamSlug(chatId).slice(0, 30), "--network", NETWORK, "--restart", "unless-stopped", "--label", `forge.mounts=${hash}`, "--label", `forge.chat=${chatId}`, "--add-host", "host.docker.internal:host-gateway", "-w", "/workspace", "-e", "HOME=/root"];
      if (this.o.memory) args.push("--memory", this.o.memory);
      if (this.o.cpus) args.push("--cpus", this.o.cpus);
      args.push("--pids-limit", "4096");
      for (const v of volumes) args.push("-v", v);
      args.push(this.o.image, "sleep", "infinity");
      await this.dk(args, 600_000);
    } else if (running !== "true") {
      await this.dk(["start", name]);
    }
    this.ready.set(chatId, hash);
    return box;
  }

  async shell(box: TeamBox, command: string, opts: ExecOptions): Promise<ExecResult> {
    const id = newId("cmd");
    const logFile = join(box.hostDir, ".forge", "logs", `${id}.log`);
    const logPath = `/workspace/.forge/logs/${id}.log`;
    writeFileSync(logFile, "");
    const envArgs = Object.entries(opts.env ?? {}).flatMap(([k, v]) => ["-e", `${k}=${v}`]);
    if (opts.background) {
      await this.dk(["exec", "-d", "-w", "/workspace", ...envArgs, box.name, "bash", "-lc", `(${command}) >> ${logPath} 2>&1`]);
      return { code: 0, timedOut: false, logPath, truncated: false, background: true };
    }
    const timeoutS = clampTimeout(opts.timeoutS);
    // `timeout` runs inside the container so the command dies there too, not just our client
    const child = spawn(this.docker, ["exec", "-w", "/workspace", ...envArgs, box.name, "timeout", "-s", "KILL", String(timeoutS), "bash", "-lc", command], {
      detached: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const r = await streamChild(child, logFile, opts, timeoutS);
    return { code: r.code === 137 && r.timedOut ? 124 : r.code, timedOut: r.timedOut || r.code === 137, truncated: r.truncated, logPath };
  }

  spawnIn(box: TeamBox, file: string, args: string[], opts: { cwd?: string; env: Record<string, string> }): ChildProcess {
    const envArgs = Object.entries(opts.env).flatMap(([k, v]) => ["-e", `${k}=${v}`]);
    return spawn(this.docker, ["exec", "-i", "-w", opts.cwd ?? "/workspace", ...envArgs, box.name, file, ...args], { stdio: ["pipe", "pipe", "pipe"] });
  }

  ptyCommand(box: TeamBox): PtyCommand {
    return { file: this.docker, args: ["exec", "-it", "-w", "/workspace", "-e", "TERM=xterm-256color", box.name, "bash", "-lc", TMUX_OR_BASH], cwd: this.o.dataDir, env: { ...minimalEnv(), TERM: "xterm-256color" } };
  }

  async previewTarget(box: TeamBox, port: number) {
    const ip = await this.dk(["inspect", "-f", `{{(index .NetworkSettings.Networks "${NETWORK}").IPAddress}}`, box.name]);
    if (!ip) bad("team machine is not running");
    return { host: ip, port };
  }

  agentBinary(): string {
    return "/opt/forge/bin/claude";
  }

  private async hasImage(): Promise<boolean> {
    return this.dk(["image", "inspect", "--format", "{{.Id}}", this.o.image], 10_000).then(
      () => true,
      () => false,
    );
  }

  async reset(chatId: string): Promise<void> {
    this.ready.delete(chatId);
    await this.dk(["rm", "-f", `forge-team-${teamSlug(chatId)}`]).catch(() => "");
  }

  async status() {
    try {
      const version = await this.dk(["version", "-f", "{{.Server.Version}}"], 10_000);
      const teams = (await this.dk(["ps", "-a", "--filter", "label=forge.chat", "--format", "{{.Names}} {{.State}}"], 10_000)).split("\n").filter(Boolean);
      const image = await this.hasImage();
      return { runtime: "docker", ok: image, docker: version, image, teams: teams.length, running: teams.filter((t) => t.endsWith(" running")).length };
    } catch (e) {
      return { runtime: "docker", ok: false, error: String((e as Error).message).slice(0, 200) };
    }
  }
}

/** Only what a shell needs: never the server's own environment (API key, app token...). */
export function minimalEnv(): Record<string, string> {
  return {
    PATH: process.env.PATH ?? "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    LANG: process.env.LANG ?? "C.UTF-8",
    TERM: "xterm-256color",
  };
}

// ---------- files in the workspace ----------

/** Map a path as the bots see it to a file on the server's disk. Only the workspace and memory folders. */
export function hostPath(box: TeamBox, path: string, mounts: StoreMount[]): { full: string; base: string; memoryStore?: string } {
  const p = path.trim();
  if (!p) bad("path required");
  if (p.includes("\0")) bad("bad path");
  let base: string;
  let rest: string;
  let memoryStore: string | undefined;
  const ws = box.workspaceRoot.replace(/\/+$/, "");
  const mem = box.memoryRoot.replace(/\/+$/, "");
  if (!p.startsWith("/")) {
    base = box.hostDir;
    rest = p;
  } else if (p === ws || p.startsWith(ws + "/") || p === "/workspace" || p.startsWith("/workspace/")) {
    base = box.hostDir;
    rest = p.startsWith(ws) ? p.slice(ws.length) : p.slice("/workspace".length);
  } else if (p.startsWith(mem + "/") || p.startsWith("/mnt/memory/")) {
    const tail = p.startsWith(mem + "/") ? p.slice(mem.length + 1) : p.slice("/mnt/memory/".length);
    const [store, ...more] = tail.split("/");
    const m = mounts.find((x) => x.name === store);
    if (!m) bad(`no memory folder ${store} for this team`);
    base = m.hostDir;
    rest = more.join("/");
    memoryStore = m.readOnly ? `${store}:ro` : store;
  } else {
    bad("file tools work under /workspace and /mnt/memory; use bash for other paths");
  }
  const full = join(base, rest.replace(/^\/+/, ""));
  // refuse anything that escapes through .. or symlinks
  let probe = full;
  for (;;) {
    try {
      const rel = relative(realpathSync(base), realpathSync(probe));
      if (rel.startsWith("..") || rel.startsWith(sep)) bad("path escapes the workspace");
      break;
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e;
      if (probe === base || dirname(probe) === probe) break;
      probe = dirname(probe);
    }
  }
  if (relative(base, full).startsWith("..")) bad("path escapes the workspace");
  // A symlink that points nowhere passes the probe above (its ENOENT walks up past it), and a write through
  // it would create the target wherever it points. Check every link on the path that exists.
  const realBase = realpathSync(base);
  let cur = base;
  for (const seg of relative(base, full).split(sep).filter(Boolean)) {
    cur = join(cur, seg);
    const st = lstatSync(cur, { throwIfNoEntry: false });
    if (!st) break;
    if (!st.isSymbolicLink()) continue;
    let target = "";
    try {
      target = realpathSync(cur);
    } catch {
      bad("path goes through a broken symlink");
    }
    const rel = relative(realBase, target);
    if (rel.startsWith("..") || rel.startsWith(sep)) bad("path escapes the workspace");
  }
  return { full, base, memoryStore };
}

const MAX_READ = 2_000_000;

export function readText(full: string, offset = 1, limit = 2000): { content: string; totalLines: number; startLine: number } {
  const st = lstatSync(full, { throwIfNoEntry: false });
  if (!st) bad("file not found");
  if (st.isDirectory()) bad("that's a folder; use list");
  if (st.size > MAX_READ) bad(`file is ${st.size} bytes; read it with bash (head/sed) instead`);
  const buf = readFileSync(full);
  if (buf.includes(0)) bad("binary file");
  const lines = buf.toString("utf8").split("\n");
  const start = Math.max(1, Math.floor(offset));
  const slice = lines.slice(start - 1, start - 1 + Math.max(1, Math.min(limit, 5000)));
  return { content: slice.join("\n"), totalLines: lines.length, startLine: start };
}

export function writeText(full: string, content: string): { bytes: number; created: boolean } {
  if (Buffer.byteLength(content) > 5_000_000) bad("content too large");
  const st = lstatSync(full, { throwIfNoEntry: false });
  const created = !st;
  mkdirSync(dirname(full), { recursive: true });
  // hostPath checked every link on the path; write to a link's checked target and never follow a link that
  // appears in between (O_NOFOLLOW), so a dangling or swapped link cannot place the file elsewhere
  let target = full;
  if (st?.isSymbolicLink()) {
    try {
      target = realpathSync(full);
    } catch {
      bad("path goes through a broken symlink");
    }
  }
  const fd = openSync(target, fsConstants.O_WRONLY | fsConstants.O_CREAT | fsConstants.O_TRUNC | fsConstants.O_NOFOLLOW, 0o644);
  try {
    writeSync(fd, content, null, "utf8");
  } finally {
    closeSync(fd);
  }
  return { bytes: Buffer.byteLength(content), created };
}

/** str_replace semantics: `old` must match exactly once (or every match with all=true). */
export function editText(full: string, oldText: string, newText: string, all = false): { replacements: number } {
  if (!oldText) bad("old text required");
  const st = lstatSync(full, { throwIfNoEntry: false });
  if (!st?.isFile()) bad("file not found");
  const text = readFileSync(full, "utf8");
  const count = text.split(oldText).length - 1;
  if (count === 0) bad("old text not found; read the file and copy the exact text, including whitespace");
  if (count > 1 && !all) bad(`old text matches ${count} times; include more surrounding lines to make it unique`);
  writeFileSync(full, all ? text.split(oldText).join(newText) : text.replace(oldText, () => newText), "utf8");
  return { replacements: all ? count : 1 };
}

export function listDir(full: string): { name: string; type: "file" | "dir" | "link"; size: number }[] {
  const st = lstatSync(full, { throwIfNoEntry: false });
  if (!st) bad("folder not found");
  if (!st.isDirectory()) bad("not a folder");
  return readdirSync(full)
    .slice(0, 1000)
    .map((name) => {
      const s = lstatSync(join(full, name));
      return { name, type: s.isSymbolicLink() ? ("link" as const) : s.isDirectory() ? ("dir" as const) : ("file" as const), size: s.size };
    })
    .sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === "dir" ? -1 : 1));
}
