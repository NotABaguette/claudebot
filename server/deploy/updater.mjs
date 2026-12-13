#!/usr/bin/env node
// forge-updater: updates this server without SSH.
//
// A tiny root service on 127.0.0.1 (Caddy exposes it at https://<server>/_update/). It knows a fixed set of
// commands and never runs anything it is sent:
//   GET  /_update/status              current commit, branch, last job
//   POST /_update/update {branch?}    git pull the configured repo, re-run install.sh, check the server is back up;
//                                     if the install or the check fails, reinstall the commit that was running before
//   POST /_update/rollback            reinstall the commit before the last update
//   POST /_update/restart             restart the Forge service
//   GET  /_update/log?job=&offset=    a job's log, from a byte offset (poll it while the job runs)
// Auth: "Authorization: Bearer <UPDATE_TOKEN>" from /etc/forge/updater.env. It is separate from the app's token:
// the phone can't trigger root actions. Repeated bad tokens lock the caller out for a while.
// Usage: node updater.mjs (config from the environment; see updater.env written by install.sh).

import { spawn } from "node:child_process";
import { createHash, timingSafeEqual } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// Starts with a letter or digit (so git can never read it as an option), no "..", no trailing "/" or ".lock".
const BRANCH_RE = /^(?!.*\.\.)(?!.*\/\/)(?!.*(?:\/|\.lock)$)[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/;
const COMMIT_RE = /^[0-9a-f]{40}$/;

/**
 * The branch to follow when FORGE_BRANCH is not set: the checkout's branch, else the remote's default branch as
 * the clone recorded it (refs/remotes/origin/HEAD), else "main" as a last resort. Never assumed up front: the
 * repository's default may be another name.
 */
export function defaultBranch(src) {
  const read = (p) => {
    try {
      return readFileSync(join(src, ".git", p), "utf8").trim();
    } catch {
      return "";
    }
  };
  const head = /^ref: refs\/heads\/(.+)$/.exec(read("HEAD"));
  if (head && BRANCH_RE.test(head[1])) return head[1];
  const remote = /^ref: refs\/remotes\/origin\/(.+)$/.exec(read("refs/remotes/origin/HEAD"));
  if (remote && BRANCH_RE.test(remote[1])) return remote[1];
  return "main";
}

/** install.sh's exit code for "Forge is installed and healthy; an optional part (the team image) failed". */
export const EX_PARTIAL = 75;

export function configFromEnv(env = process.env) {
  return {
    token: env.UPDATE_TOKEN ?? "",
    host: env.UPDATER_HOST ?? "127.0.0.1",
    port: Number(env.UPDATER_PORT ?? 8796),
    src: env.FORGE_SRC ?? "/opt/forge/src",
    repo: env.FORGE_REPO ?? "",
    branch: env.FORGE_BRANCH || defaultBranch(env.FORGE_SRC ?? "/opt/forge/src"),
    stateDir: env.UPDATER_STATE_DIR ?? "/var/lib/forge-updater",
    installArgv: env.UPDATER_INSTALL ? JSON.parse(env.UPDATER_INSTALL) : null, // default: bash <src>/server/deploy/install.sh
    installEnv: { FORGE_UPDATE: "1" },
    healthUrl: env.UPDATER_HEALTH_URL ?? "http://127.0.0.1:8787/health",
    healthTimeoutMs: Number(env.UPDATER_HEALTH_TIMEOUT_MS ?? 60_000),
    restartArgv: env.UPDATER_RESTART ? JSON.parse(env.UPDATER_RESTART) : ["systemctl", "restart", "forge"],
    jobTimeoutMs: Number(env.UPDATER_JOB_TIMEOUT_MS ?? 45 * 60_000),
    selfPath: fileURLToPath(import.meta.url),
  };
}

export function createUpdater(cfg) {
  if (!cfg.token || cfg.token.length < 32) throw new Error("UPDATE_TOKEN must be set (32+ characters)");
  if (!cfg.repo) throw new Error("FORGE_REPO must be set");
  if (!BRANCH_RE.test(cfg.branch)) throw new Error("FORGE_BRANCH is not a valid branch name");
  const logDir = join(cfg.stateDir, "logs");
  mkdirSync(logDir, { recursive: true, mode: 0o700 });
  const stateFile = join(cfg.stateDir, "state.json");
  const selfHash = hashFile(cfg.selfPath);
  let state = existsSync(stateFile) ? JSON.parse(readFileSync(stateFile, "utf8")) : { previousCommit: null, branch: cfg.branch, jobs: [] };
  let running = null; // the job in progress
  const failures = new Map(); // ip -> [timestamps]
  let onIdle = () => {};

  const save = () => writeFileSync(stateFile, JSON.stringify(state, null, 2), { mode: 0o600 });
  const logPath = (id) => join(logDir, `${id}.log`);

  // ---------- auth ----------
  function locked(ip) {
    const recent = (failures.get(ip) ?? []).filter((t) => Date.now() - t < 10 * 60_000);
    failures.set(ip, recent);
    return recent.length >= 5;
  }
  function authorized(req) {
    const m = /^Bearer (.+)$/.exec(req.headers.authorization ?? "");
    if (!m) return false;
    const a = Buffer.from(m[1]);
    const b = Buffer.from(cfg.token);
    return a.length === b.length && timingSafeEqual(a, b);
  }

  // ---------- jobs ----------
  function run(job, argv, opts = {}) {
    return new Promise((resolve) => {
      appendFileSync(logPath(job.id), `\n$ ${argv.join(" ")}\n`);
      const child = spawn(argv[0], argv.slice(1), {
        cwd: opts.cwd ?? cfg.src,
        env: { ...process.env, ...(opts.env ?? {}), GIT_TERMINAL_PROMPT: "0" },
        stdio: ["ignore", "pipe", "pipe"],
      });
      const write = (d) => appendFileSync(logPath(job.id), d);
      child.stdout.on("data", write);
      child.stderr.on("data", write);
      const timer = setTimeout(() => child.kill("SIGKILL"), opts.timeoutMs ?? cfg.jobTimeoutMs);
      child.on("error", (e) => write(`${e.message}\n`));
      child.on("close", (code) => {
        clearTimeout(timer);
        resolve(code ?? 1);
      });
    });
  }

  async function git(job, args) {
    return run(job, ["git", "-C", cfg.src, ...args], { timeoutMs: 5 * 60_000 });
  }

  function currentCommit() {
    try {
      const head = readFileSync(join(cfg.src, ".git", "HEAD"), "utf8").trim();
      if (COMMIT_RE.test(head)) return head;
      const ref = head.replace(/^ref: /, "");
      const loose = join(cfg.src, ".git", ref);
      if (existsSync(loose)) return readFileSync(loose, "utf8").trim();
      const packed = readFileSync(join(cfg.src, ".git", "packed-refs"), "utf8");
      return packed.split("\n").find((l) => l.endsWith(` ${ref}`))?.split(" ")[0] ?? null;
    } catch {
      return null;
    }
  }

  async function install(job) {
    const argv = cfg.installArgv ?? ["bash", join(cfg.src, "server", "deploy", "install.sh")];
    return run(job, argv, { env: cfg.installEnv });
  }

  async function healthy(job) {
    const until = Date.now() + cfg.healthTimeoutMs;
    while (Date.now() < until) {
      try {
        const r = await fetch(cfg.healthUrl, { signal: AbortSignal.timeout(5000) });
        // 401 is fine: the server is up and answering; it just wants the app token
        if (r.status === 200 || r.status === 401) {
          appendFileSync(logPath(job.id), `\nserver is up (health ${r.status})\n`);
          return true;
        }
      } catch {
        // not up yet
      }
      await new Promise((res) => setTimeout(res, 1000));
    }
    appendFileSync(logPath(job.id), `\nserver did not come back within ${Math.round(cfg.healthTimeoutMs / 1000)}s\n`);
    return false;
  }

  /** Check out `target` (a branch to fetch, or a commit we had before) and install it. */
  async function deploy(job, target) {
    if (target.branch) {
      if ((await git(job, ["fetch", "--depth", "50", cfg.repo, target.branch])) !== 0) return "fetch failed";
      if ((await git(job, ["checkout", "-f", "-B", target.branch, "FETCH_HEAD"])) !== 0) return "checkout failed";
    } else {
      if ((await git(job, ["cat-file", "-e", `${target.commit}^{commit}`])) !== 0) {
        if ((await git(job, ["fetch", "--depth", "50", cfg.repo, target.commit])) !== 0) return "fetch failed";
      }
      if ((await git(job, ["checkout", "-f", target.commit])) !== 0) return "checkout failed";
    }
    const code = await install(job);
    // A partial install (the server is up, an optional part failed) is kept, not rolled back: rolling back would
    // run the same optional step again and fail the same way. The next update retries it.
    if (code === EX_PARTIAL) {
      job.warning = "installed; an optional part failed and is retried on the next update (see the log)";
      appendFileSync(logPath(job.id), `\n${job.warning}\n`);
    } else if (code !== 0) return "install failed";
    // the local health check only (127.0.0.1, plain HTTP): never a public TLS check that may not be ready yet
    if (!(await healthy(job))) return "server did not come back";
    return null;
  }

  function startJob(action, fn) {
    if (running) return { error: 409, message: `a ${running.action} is already running (${running.id})` };
    const id = `${new Date().toISOString().replace(/[-:]/g, "").replace(/\..*/, "")}-${action}`;
    const job = { id, action, status: "running", startedAt: new Date().toISOString(), finishedAt: null, commitBefore: currentCommit(), commitAfter: null, error: null, warning: null };
    writeFileSync(logPath(id), `forge-updater ${action} started ${job.startedAt}\n`, { mode: 0o600 });
    running = job;
    state.jobs = [job, ...state.jobs].slice(0, 20);
    save();
    pruneLogs();
    (async () => {
      try {
        await fn(job);
      } catch (e) {
        job.status = "failed";
        job.error = String(e?.message ?? e);
      }
      job.finishedAt = new Date().toISOString();
      job.commitAfter = currentCommit();
      appendFileSync(logPath(id), `\nforge-updater ${action} ${job.status}${job.error ? `: ${job.error}` : ""} ${job.finishedAt}\n`);
      running = null;
      save();
      // install.sh may have replaced this program: exit so systemd starts the new one
      if (hashFile(cfg.selfPath) !== selfHash) {
        appendFileSync(logPath(id), "forge-updater changed: restarting it\n");
        setTimeout(() => process.exit(0), 500);
      }
      onIdle();
    })();
    return { job: id };
  }

  function update(branch) {
    return startJob("update", async (job) => {
      const before = job.commitBefore;
      const err = await deploy(job, { branch });
      if (!err) {
        job.status = "done";
        if (before && before !== currentCommit()) state.previousCommit = before;
        state.branch = branch;
        return;
      }
      job.error = err;
      if (!before) {
        job.status = "failed";
        return;
      }
      appendFileSync(logPath(job.id), `\n${err}: rolling back to ${before}\n`);
      const back = await deploy(job, { commit: before });
      job.status = back ? "failed" : "rolled_back";
      if (back) job.error = `${err}; rollback also failed: ${back}`;
    });
  }

  function rollback() {
    const target = state.previousCommit;
    if (!target) return { error: 400, message: "nothing to roll back to yet" };
    return startJob("rollback", async (job) => {
      const err = await deploy(job, { commit: target });
      if (err) {
        job.status = "failed";
        job.error = err;
        return;
      }
      job.status = "done";
      state.previousCommit = job.commitBefore;
    });
  }

  function restart() {
    return startJob("restart", async (job) => {
      const code = await run(job, cfg.restartArgv, { timeoutMs: 60_000 });
      job.status = code === 0 && (await healthy(job)) ? "done" : "failed";
    });
  }

  function pruneLogs() {
    const keep = new Set(state.jobs.map((j) => `${j.id}.log`));
    for (const f of readdirSync(logDir)) if (!keep.has(f)) rmSync(join(logDir, f), { force: true });
  }

  // ---------- http ----------
  async function handle(req, res) {
    const url = new URL(req.url ?? "/", "http://updater");
    const ip = String(req.headers["x-forwarded-for"] ?? req.socket.remoteAddress ?? "").split(",")[0].trim();
    const send = (status, body) => {
      res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify(body));
    };
    // Caddy passes /_update/<command>; `tailscale serve --set-path /_update` strips the prefix
    const path = url.pathname.replace(/^\/_update(?=\/)/, "");
    if (locked(ip)) return send(429, { error: "too many bad tokens; try again in 10 minutes" });
    if (!authorized(req)) {
      failures.get(ip).push(Date.now());
      return send(401, { error: "unauthorized" });
    }
    const route = `${req.method} ${path}`;
    let body = {};
    if (req.method === "POST") {
      let raw = "";
      for await (const chunk of req) {
        raw += chunk;
        if (raw.length > 10_000) return send(413, { error: "body too large" });
      }
      try {
        body = raw ? JSON.parse(raw) : {};
      } catch {
        return send(400, { error: "invalid JSON" });
      }
    }
    const reply = (r) => (r.error ? send(r.error, { error: r.message }) : send(202, r));
    switch (route) {
      case "GET /status":
        return send(200, { commit: currentCommit(), branch: state.branch, previousCommit: state.previousCommit, running: running?.id ?? null, jobs: state.jobs.slice(0, 5) });
      case "POST /update": {
        const branch = body.branch ?? state.branch ?? cfg.branch;
        if (typeof branch !== "string" || !BRANCH_RE.test(branch)) return send(400, { error: "invalid branch name" });
        return reply(update(branch));
      }
      case "POST /rollback":
        return reply(rollback());
      case "POST /restart":
        return reply(restart());
      case "GET /log": {
        const id = url.searchParams.get("job") ?? state.jobs[0]?.id;
        const job = state.jobs.find((j) => j.id === id);
        if (!job) return send(404, { error: "no such job" });
        const offset = Math.max(0, Number(url.searchParams.get("offset") ?? 0) || 0);
        const all = existsSync(logPath(id)) ? readFileSync(logPath(id)) : Buffer.alloc(0);
        const chunk = all.subarray(offset, offset + 256 * 1024);
        return send(200, { job: id, status: job.status, offset: offset + chunk.length, text: chunk.toString("utf8"), done: job.status !== "running" });
      }
      default:
        return send(404, { error: "unknown command" });
    }
  }

  return {
    handle,
    get running() {
      return running;
    },
    /** Tests: resolves when no job is running. */
    idle: () => (running ? new Promise((r) => (onIdle = r)) : Promise.resolve()),
  };
}

function hashFile(path) {
  try {
    return createHash("sha256").update(readFileSync(path)).digest("hex");
  } catch {
    return "";
  }
}

// ---------- main ----------
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const cfg = configFromEnv();
  const u = createUpdater(cfg);
  if (!existsSync(cfg.src) || !statSync(cfg.src).isDirectory()) console.warn(`warning: ${cfg.src} does not exist yet`);
  createServer((req, res) => {
    u.handle(req, res).catch((e) => {
      console.error(e);
      if (!res.headersSent) res.writeHead(500).end();
    });
  }).listen(cfg.port, cfg.host, () => console.log(`forge-updater listening on ${cfg.host}:${cfg.port}`));
}
