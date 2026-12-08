#!/usr/bin/env node
// Talks to forge-updater on your server: update it to the latest commit of its branch, roll back, restart, or check.
//
//   FORGE_UPDATE_TOKEN=... node scripts/update.mjs https://<server> [update|status|rollback|restart|log] [--branch <name>]
//
// "update" (the default) pulls the repo, re-runs install.sh and waits until the server answers again; if that
// fails, the server goes back to the commit it was running. The log streams here while it works.
const [url, command = "update", ...rest] = process.argv.slice(2);
const token = process.env.FORGE_UPDATE_TOKEN;
const flag = (n) => {
  const i = rest.indexOf(`--${n}`);
  return i >= 0 ? rest[i + 1] : undefined;
};
if (!url || !/^https?:\/\//.test(url) || !token) {
  console.error("Usage: FORGE_UPDATE_TOKEN=... node scripts/update.mjs https://<server> [update|status|rollback|restart|log] [--branch <name>]");
  process.exit(2);
}
const base = `${url.replace(/\/$/, "")}/_update`;

async function call(method, path, body) {
  const r = await fetch(`${base}${path}`, {
    method,
    headers: { authorization: `Bearer ${token}`, ...(body ? { "content-type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(30_000),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`${r.status}: ${data.error ?? r.statusText}`);
  return data;
}

async function follow(job) {
  let offset = 0;
  let misses = 0;
  while (true) {
    let r;
    try {
      r = await call("GET", `/log?job=${encodeURIComponent(job)}&offset=${offset}`);
      misses = 0;
    } catch (e) {
      // the updater restarts itself when an update changed it; give it a moment
      if (++misses > 30) throw e;
      await new Promise((res) => setTimeout(res, 2000));
      continue;
    }
    if (r.text) process.stdout.write(r.text);
    offset = r.offset;
    if (r.done) return r.status;
    await new Promise((res) => setTimeout(res, 1500));
  }
}

try {
  if (command === "status") {
    console.log(JSON.stringify(await call("GET", "/status"), null, 2));
  } else if (command === "log") {
    await follow(flag("job") ?? (await call("GET", "/status")).jobs[0]?.id);
  } else if (["update", "rollback", "restart"].includes(command)) {
    const branch = flag("branch");
    const { job } = await call("POST", `/${command}`, command === "update" && branch ? { branch } : {});
    console.log(`started ${job}`);
    const status = await follow(job);
    const after = await call("GET", "/status");
    console.log(`\n${command}: ${status}. Running ${after.branch} @ ${String(after.commit).slice(0, 7)}`);
    process.exit(status === "done" ? 0 : 1);
  } else {
    console.error(`unknown command: ${command}`);
    process.exit(2);
  }
} catch (e) {
  console.error(String(e.message ?? e));
  process.exit(1);
}
