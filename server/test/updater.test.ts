import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { type Server, createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
// @ts-expect-error plain JS module (runs without a build on the server)
import { createUpdater, defaultBranch } from "../deploy/updater.mjs";

const TOKEN = "u".repeat(40);
let dir: string;
let origin: string;
let src: string;
let servers: Server[] = [];
let healthPort = 0;

const git = (cwd: string, ...args: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", ...args], { cwd, encoding: "utf8" }).trim();

/** A commit in the origin repo whose install.sh records the commit it installed, and fails when told to. */
function commit(message: string, fail: boolean | number = false): string {
  mkdirSync(join(origin, "server/deploy"), { recursive: true });
  writeFileSync(
    join(origin, "server/deploy/install.sh"),
    `#!/bin/bash\necho "installing ${message} (FORGE_UPDATE=$FORGE_UPDATE)"\ngit -C "$(dirname "$0")/../.." rev-parse HEAD >> "${dir}/installed"\nexit ${typeof fail === "number" ? fail : fail ? 1 : 0}\n`,
  );
  git(origin, "add", "-A");
  git(origin, "commit", "-qm", message);
  return git(origin, "rev-parse", "HEAD");
}
const installed = () => readFileSync(join(dir, "installed"), "utf8").trim().split("\n");

async function listen(handler: Parameters<typeof createServer>[1]): Promise<number> {
  const s = createServer(handler);
  servers.push(s);
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", r));
  return (s.address() as { port: number }).port;
}

let u: any;
let port = 0;
async function start(over: Record<string, unknown> = {}) {
  u = createUpdater({
    token: TOKEN,
    host: "127.0.0.1",
    port: 0,
    src,
    repo: origin,
    branch: "main",
    stateDir: join(dir, "state"),
    installArgv: null,
    installEnv: { FORGE_UPDATE: "1" },
    healthUrl: `http://127.0.0.1:${healthPort}/health`,
    healthTimeoutMs: 3000,
    restartArgv: ["true"],
    jobTimeoutMs: 30_000,
    selfPath: join(dir, "nonexistent"),
    ...over,
  });
  port = await listen((req, res) => void u.handle(req, res));
}
const call = (method: string, path: string, body?: unknown, token: string | null = TOKEN, ip = "1.2.3.4") =>
  fetch(`http://127.0.0.1:${port}${path}`, {
    method,
    headers: { "x-forwarded-for": ip, ...(token ? { authorization: `Bearer ${token}` } : {}), ...(body ? { "content-type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
const json = async (r: Response) => r.json() as Promise<any>;

beforeEach(async () => {
  dir = mkdtempSync(join(tmpdir(), "forge-updater-"));
  origin = join(dir, "origin");
  src = join(dir, "src");
  mkdirSync(origin);
  git(origin, "init", "-q");
  commit("v1");
  execFileSync("git", ["clone", "-q", "--depth", "1", "--branch", "main", `file://${origin}`, src]);
  healthPort = await listen((_req, res) => res.writeHead(401).end()); // a running Forge answers 401 without the app token
});
afterEach(() => {
  for (const s of servers) s.close();
  servers = [];
});

describe("forge-updater", () => {
  it("needs its own token and locks out repeated bad tries", async () => {
    expect(() => createUpdater({ token: "short", repo: origin, branch: "main", stateDir: dir })).toThrow(/UPDATE_TOKEN/);
    await start();
    expect((await call("GET", "/_update/status", undefined, null)).status).toBe(401);
    for (let i = 0; i < 4; i++) expect((await call("GET", "/_update/status", undefined, "x".repeat(40))).status).toBe(401); // 5 bad tries
    expect((await call("GET", "/_update/status")).status).toBe(429); // even with the right token, for a while
    expect((await call("GET", "/_update/status", undefined, TOKEN, "5.6.7.8")).status).toBe(200); // other callers aren't affected
    expect((await call("POST", "/_update/exec", { cmd: "id" }, TOKEN, "5.6.7.8")).status).toBe(404);
  });

  it("pulls the latest commit, reinstalls, checks the server is up, and can roll back", async () => {
    await start();
    const v1 = git(src, "rev-parse", "HEAD");
    const v2 = commit("v2");
    const r = await call("POST", "/_update/update", {});
    expect(r.status).toBe(202);
    const { job } = await json(r);
    expect((await call("POST", "/_update/update", {})).status).toBe(409); // one at a time
    await u.idle();
    const status = await json(await call("GET", "/_update/status"));
    expect(status).toMatchObject({ commit: v2, branch: "main", previousCommit: v1, running: null });
    expect(status.jobs[0]).toMatchObject({ id: job, action: "update", status: "done", commitBefore: v1, commitAfter: v2 });
    const log = await json(await call("GET", `/_update/log?job=${job}`));
    expect(log.text).toContain("installing v2 (FORGE_UPDATE=1)");
    expect(log.text).toContain("server is up (health 401)");
    expect(log.done).toBe(true);
    const more = await json(await call("GET", `/_update/log?job=${job}&offset=${log.offset}`));
    expect(more.text).toBe("");

    expect((await call("POST", "/_update/rollback")).status).toBe(202);
    await u.idle();
    expect(await json(await call("GET", "/_update/status"))).toMatchObject({ commit: v1, previousCommit: v2 });
    expect(installed()).toEqual([v2, v1]);
  });

  it("goes back to the running commit when the new one fails to install", async () => {
    await start();
    const v1 = git(src, "rev-parse", "HEAD");
    const bad = commit("v2-broken", true);
    await call("POST", "/_update/update", {});
    await u.idle();
    const status = await json(await call("GET", "/_update/status"));
    expect(status.commit).toBe(v1);
    expect(status.previousCommit).toBeNull();
    expect(status.jobs[0]).toMatchObject({ status: "rolled_back", error: "install failed" });
    expect(installed()).toEqual([bad, v1]);
  });

  it("rolls back when the server doesn't come back after the install", async () => {
    await start({ healthUrl: "http://127.0.0.1:1/health", healthTimeoutMs: 300 });
    commit("v2");
    await call("POST", "/_update/update", {});
    await u.idle();
    const status = await json(await call("GET", "/_update/status"));
    // the old commit can't answer either in this test, so the rollback is reported as failed too
    expect(status.jobs[0].status).toBe("failed");
    expect(status.jobs[0].error).toMatch(/server did not come back; rollback also failed: server did not come back/);
  });

  it("only accepts real branch names, and updates to another branch", async () => {
    await start();
    for (const branch of ["../etc", "-x", "a b", "--upload-pack=sh", "x;id", "/abs"]) {
      expect((await call("POST", "/_update/update", { branch })).status, branch).toBe(400);
    }
    git(origin, "checkout", "-qb", "feature");
    const f = commit("feature work");
    expect((await call("POST", "/_update/update", { branch: "feature" })).status).toBe(202);
    await u.idle();
    expect(await json(await call("GET", "/_update/status"))).toMatchObject({ commit: f, branch: "feature" });
    expect((await call("POST", "/_update/restart")).status).toBe(202);
    await u.idle();
    expect((await json(await call("GET", "/_update/status"))).jobs[0]).toMatchObject({ action: "restart", status: "done" });
  });

  it("works without the /_update prefix (tailscale serve strips it)", async () => {
    await start();
    expect((await call("GET", "/status")).status).toBe(200);
  });

  it("keeps a partial install (server up, optional part failed) instead of rolling back", async () => {
    await start();
    const v2 = commit("v2-partial", 75);
    await call("POST", "/_update/update", {});
    await u.idle();
    const status = await json(await call("GET", "/_update/status"));
    expect(status.commit).toBe(v2);
    expect(status.jobs[0]).toMatchObject({ status: "done", error: null });
    expect(status.jobs[0].warning).toMatch(/optional part failed/);
    expect(installed()).toEqual([v2]); // installed once: no rollback, no second run
  });

  it("follows the checkout's branch, or the remote's default, never an assumed main", () => {
    expect(defaultBranch(src)).toBe("main"); // this checkout is on main
    git(origin, "checkout", "-q", "-b", "trunk");
    const other = join(dir, "other");
    execFileSync("git", ["clone", "-q", `file://${origin}`, other]);
    expect(defaultBranch(other)).toBe("trunk");
    git(other, "checkout", "-q", "--detach");
    expect(defaultBranch(other)).toBe("trunk"); // detached: origin/HEAD from the clone
    expect(defaultBranch(join(dir, "nowhere"))).toBe("main");
  });
});
