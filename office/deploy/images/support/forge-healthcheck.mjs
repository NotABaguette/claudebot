// forge-server container healthcheck: Forge's own /health answers, with the app token from the environment.
// Healthy means the HTTP API is up. The team-machine runtime is reported but does not decide health: a missing
// forge-workspace image is a release fault the updater's selfcheck reports, not a reason to restart Forge.
const port = process.env.FORGE_PORT || "8787";
const token = process.env.APP_TOKEN || "";
try {
  const res = await fetch(`http://127.0.0.1:${port}/health`, {
    headers: { authorization: `Bearer ${token}` },
    signal: AbortSignal.timeout(8000),
  });
  if (!res.ok) {
    console.error(`forge /health answered ${res.status}`);
    process.exit(1);
  }
  const body = await res.json();
  if (body.ok !== true) {
    console.error("forge /health: ok is not true");
    process.exit(1);
  }
  process.exit(0);
} catch (e) {
  console.error(`forge /health unreachable: ${e instanceof Error ? e.message : String(e)}`);
  process.exit(1);
}
