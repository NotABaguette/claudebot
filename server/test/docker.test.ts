// Real Docker: run with FORGE_DOCKER_TEST=1 after building the workspace image
// (docker build -t forge-workspace:latest -f deploy/workspace.Dockerfile deploy). CI does this on ubuntu.
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DockerRuntime, type StoreMount, type TeamBox } from "../src/machine.ts";
import { findAgentBinary } from "../src/main.ts";

const enabled = process.env.FORGE_DOCKER_TEST === "1";
const image = process.env.FORGE_WORKSPACE_IMAGE ?? "forge-workspace:latest";

/** The Python data libraries every team machine has, for reading workbooks and documents (desk work). */
const DATA_LIBS = { pandas: "pandas", openpyxl: "openpyxl", "python-calamine": "python_calamine", defusedxml: "defusedxml", lxml: "lxml" };

// No Docker needed: what the image recipe promises, read from the recipe itself.
describe("the team image recipe", () => {
  const recipe = readFileSync(new URL("../deploy/workspace.Dockerfile", import.meta.url), "utf8");
  const arg = (name: string) => new RegExp(`^ARG ${name}=(.*)$`, "m").exec(recipe)?.[1];

  it("bakes in the data libraries at pinned versions, and checks they import", () => {
    for (const [pkg, mod] of Object.entries(DATA_LIBS)) {
      expect(recipe, pkg).toMatch(new RegExp(`\\s${pkg}==\\d+(\\.\\d+)+\\s`));
      expect(recipe, mod).toMatch(new RegExp(`import [^\\n]*\\b${mod}\\b`));
    }
    expect(recipe).toMatch(/\snumpy==\d+(\.\d+)+\s/); // pandas' own dependency does not float either
    expect(recipe).toContain("--only-binary=:all:"); // wheels only: nothing is compiled during the build
  });

  it("can take an internal apt mirror and Python package index, defaulting to the public ones", () => {
    expect(arg("APT_MIRROR")).toBe(""); // empty: Ubuntu's own sources, unchanged
    expect(arg("PIP_INDEX_URL")).toBe("https://pypi.org/simple");
    expect(arg("PIP_TRUSTED_HOST")).toBe("");
    // the mirror is applied before the first apt-get, and only when given
    expect(recipe.indexOf("ARG APT_MIRROR")).toBeLessThan(recipe.indexOf("apt-get update"));
    expect(recipe).toMatch(/if \[ -n "\$APT_MIRROR" \]/);
    // the index stays configured in the image, so a bot's own pip install uses it too
    expect(recipe).toContain("/etc/pip.conf");
  });
});

describe.skipIf(!enabled)("docker runtime", () => {
  let dir: string;
  let rt: DockerRuntime;
  let box: TeamBox;
  let mounts: StoreMount[];
  const chatId = `ci-${Date.now()}`;

  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), "forge-docker-"));
    for (const s of ["you", "skills"]) mkdirSync(join(dir, "brain", s), { recursive: true });
    writeFileSync(join(dir, "brain", "skills", "README.md"), "skills index");
    mounts = [
      { name: "you", hostDir: join(dir, "brain", "you"), readOnly: false },
      { name: "skills", hostDir: join(dir, "brain", "skills"), readOnly: true },
    ];
    rt = new DockerRuntime({ dataDir: dir, image, agentBinDir: dirname(findAgentBinary()), memory: "1g", cpus: "1" });
    box = await rt.ensureTeam(chatId, mounts);
  }, 300_000);

  afterAll(async () => {
    await rt?.reset(chatId);
    // files written by root in the container: remove them from inside a container
    spawnSync("docker", ["run", "--rm", "-v", `${dir}:/d`, image, "rm", "-rf", "/d/teams", "/d/brain"]);
    rmSync(dir, { recursive: true, force: true });
  });

  it("runs commands in the team container and streams output", async () => {
    let streamed = "";
    const r = await rt.shell(box, "echo hi-from-$(hostname); echo err >&2; pwd; exit 4", { onOutput: (_s, d) => (streamed += d) });
    expect(r.code).toBe(4);
    expect(streamed).toContain("hi-from-");
    expect(streamed).toContain("/workspace");
    expect(readFileSync(join(box.hostDir, r.logPath.replace("/workspace/", "")), "utf8")).toContain("err");
  });

  it("keeps /workspace on the server's disk", async () => {
    await rt.shell(box, "mkdir -p app && echo persisted > app/x.txt", {});
    expect(readFileSync(join(box.hostDir, "app", "x.txt"), "utf8").trim()).toBe("persisted");
  });

  it("mounts memory, with skills read-only", async () => {
    const w = await rt.shell(box, "echo note > /mnt/memory/you/n.md && cat /mnt/memory/skills/README.md", {});
    expect(w.code).toBe(0);
    expect(readFileSync(join(dir, "brain", "you", "n.md"), "utf8").trim()).toBe("note");
    const ro = await rt.shell(box, "touch /mnt/memory/skills/x", {});
    expect(ro.code).not.toBe(0);
  });

  it("kills commands that run too long", async () => {
    const r = await rt.shell(box, "sleep 30", { timeoutS: 2 });
    expect(r.timedOut).toBe(true);
  }, 20_000);

  it("runs background servers and reaches them for previews", async () => {
    const r = await rt.shell(box, "python3 -m http.server 8123 --directory /workspace/app", { background: true });
    expect(r.background).toBe(true);
    const target = await rt.previewTarget(box, 8123);
    let body = "";
    for (let i = 0; i < 40 && !body; i++) {
      body = await fetch(`http://${target.host}:${target.port}/x.txt`).then((x) => (x.ok ? x.text() : ""), () => "");
      if (!body) await new Promise((res) => setTimeout(res, 250));
    }
    expect(body.trim()).toBe("persisted");
  }, 30_000);

  it("can run the agent binary inside the container, without any API key", async () => {
    const r = await rt.shell(box, `${rt.agentBinary()} --version; env | grep -c ANTHROPIC || true`, {});
    const log = readFileSync(join(box.hostDir, r.logPath.replace("/workspace/", "")), "utf8");
    expect(r.code).toBe(0);
    expect(log).toMatch(/\d+\.\d+\.\d+/);
    expect(log.trim().split("\n").pop()).toBe("0");
  });

  it("has the data libraries for workbooks and documents", async () => {
    const mods = Object.values(DATA_LIBS);
    const r = await rt.shell(box, `python3 -c "import ${mods.join(", ")}; print('imported', ${mods.length})"`, {});
    const log = readFileSync(join(box.hostDir, r.logPath.replace("/workspace/", "")), "utf8");
    expect(r.code).toBe(0);
    expect(log).toContain(`imported ${mods.length}`);
  });

  it("has no docker socket or host access", async () => {
    const r = await rt.shell(box, "test -S /var/run/docker.sock && echo SOCK || echo none", {});
    const log = readFileSync(join(box.hostDir, r.logPath.replace("/workspace/", "")), "utf8");
    expect(log.trim()).toBe("none");
  });

  it("recreates the container when members change, keeping the workspace", async () => {
    mkdirSync(join(dir, "brain", "bot-x"), { recursive: true });
    const before = execFileSync("docker", ["inspect", "-f", "{{.Id}}", box.name]).toString().trim();
    box = await rt.ensureTeam(chatId, [...mounts, { name: "bot-x", hostDir: join(dir, "brain", "bot-x"), readOnly: false }]);
    const after = execFileSync("docker", ["inspect", "-f", "{{.Id}}", box.name]).toString().trim();
    expect(after).not.toBe(before);
    const r = await rt.shell(box, "cat app/x.txt && ls /mnt/memory", {});
    expect(r.code).toBe(0);
    expect(existsSync(join(box.hostDir, "app", "x.txt"))).toBe(true);
  }, 120_000);

  it("reports status and resets", async () => {
    const s = await rt.status();
    expect(s).toMatchObject({ runtime: "docker", ok: true });
    await rt.reset(chatId);
    expect(spawnSync("docker", ["inspect", box.name]).status).not.toBe(0);
    box = await rt.ensureTeam(chatId, mounts);
    expect(readFileSync(join(box.hostDir, "app", "x.txt"), "utf8").trim()).toBe("persisted");
  }, 120_000);
});
