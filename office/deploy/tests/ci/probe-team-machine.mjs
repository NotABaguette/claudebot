// U1 first task: forge-server, running in its container, creates and drives a team machine through the host's
// Docker socket with /srv/forge mounted at the same path. Runs INSIDE the forge-server container while Forge is up:
//   docker cp probe-team-machine.mjs forge-office-forge-server-1:/tmp/probe.mjs
//   docker exec forge-office-forge-server-1 node /tmp/probe.mjs
// It uses Forge's own DockerRuntime from the built server (dist/machine.js): the code path every team chat takes.
// Prints one JSON line with every check; exits 1 if any fails. Removes the probe's team machine at the end
// unless PROBE_KEEP=1.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { DockerRuntime } from "/opt/forge/server/dist/machine.js";

const dataDir = process.env.FORGE_DATA_DIR ?? "/srv/forge";
const image = process.env.FORGE_WORKSPACE_IMAGE ?? "forge-workspace:latest";
const internalPort = Number(process.env.FORGE_INTERNAL_PORT ?? 8788);
const chatId = process.env.PROBE_CHAT ?? "u1-probe";
const checks = {};
let failed = false;
const check = (name, ok, detail) => {
  checks[name] = { ok: !!ok, ...(detail === undefined ? {} : { detail }) };
  if (!ok) failed = true;
};
const collect = () => {
  const out = [];
  return { out, onOutput: (_s, d) => out.push(d), text: () => out.join("") };
};

// a memory folder, as Forge mounts the brain's stores (read-only here)
const memDir = join(dataDir, "u1-probe", "memory");
mkdirSync(memDir, { recursive: true });
writeFileSync(join(memDir, "seed.txt"), "seed-from-forge-server\n");

// the same agent-binary folder the running server staged at boot (main.ts stageAgentBinary)
const rt = new DockerRuntime({ dataDir, image, agentBinDir: join(dataDir, "agent-bin"), memory: "1g", cpus: "1" });
try {
  const box = await rt.ensureTeam(chatId, [{ name: "probe", hostDir: memDir, readOnly: true }]);
  check("team_machine_created", true, box.name);

  const a = collect();
  const r = await rt.shell(box, "set -e; echo from-team-machine > /workspace/u1-probe.txt; cat /mnt/memory/probe/seed.txt; test -x /opt/forge/bin/claude && echo agent-binary-ok; echo uid=$(id -u)", { timeoutS: 60, onOutput: a.onOutput });
  check("exec_in_team_machine", r.code === 0, { code: r.code, output: a.text().trim() });
  check("memory_mount_same_path", a.text().includes("seed-from-forge-server"));
  check("agent_binary_mount_same_path", a.text().includes("agent-binary-ok"));

  // what the team machine wrote under /workspace is the host's /srv/forge/teams/<slug>, seen here at that path
  let seen = "";
  try {
    seen = readFileSync(join(box.hostDir, "u1-probe.txt"), "utf8");
  } catch (e) {
    seen = `unreadable: ${e.message}`;
  }
  check("workspace_bind_same_path", seen === "from-team-machine\n", { hostDir: box.hostDir, seen: seen.trim() });

  // the path agent runs take (docker exec -i with pipes)
  const child = rt.spawnIn(box, "bash", ["-lc", "echo spawn-ok"], { env: {} });
  const spawned = await new Promise((resolve) => {
    let s = "";
    child.stdout.on("data", (d) => (s += d));
    child.on("close", (code) => resolve({ code, s }));
  });
  check("spawn_in_team_machine", spawned.code === 0 && spawned.s.includes("spawn-ok"), spawned);

  // Forge's internal listener (model proxy, MCP hub) on the forge network's gateway, reached from the team machine
  const gateway = await rt.ensureNetwork();
  const c = collect();
  await rt.shell(box, `curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://${gateway}:${internalPort}/ || true`, { timeoutS: 20, onOutput: c.onOutput });
  const code = c.text().trim().slice(-3);
  check("internal_listener_from_team_machine", /^[1-5][0-9][0-9]$/.test(code), { url: `http://${gateway}:${internalPort}/`, http: code });

  // previews: Forge reaches a server a bot started, at the team machine's address
  await rt.shell(box, "cd /workspace && nohup python3 -m http.server 8765 >/dev/null 2>&1 &", { timeoutS: 10, background: true });
  const target = await rt.previewTarget(box, 8765);
  let status = 0;
  for (let i = 0; i < 20 && status !== 200; i++) {
    await new Promise((res) => setTimeout(res, 500));
    status = await fetch(`http://${target.host}:${target.port}/u1-probe.txt`, { signal: AbortSignal.timeout(2000) }).then((x) => x.status, () => 0);
  }
  check("preview_reachable_from_forge", status === 200, { target, status });
} catch (e) {
  check("probe_ran", false, String(e?.stack ?? e));
} finally {
  if (process.env.PROBE_KEEP !== "1") await rt.reset(chatId).catch(() => {});
}
console.log(JSON.stringify({ ok: !failed, image, dataDir, checks }));
process.exit(failed ? 1 : 0);
