import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { handle, signPreview } from "../src/index.ts";
import { resetWebCache } from "../src/webapp.ts";
import { COOKIE, FAIL_DELAY_MS, authorizeUpgrade } from "../src/websession.ts";
import { APP_TOKEN, type Harness, makeHarness, req } from "./helpers.ts";

const ORIGIN = "https://forge.test";
FAIL_DELAY_MS.value = 1;

let h: Harness;
beforeEach(() => {
  h = makeHarness();
});

/** A request as the web app sends it: cookie, its own Origin and the CSRF header. */
function web(method: string, path: string, opts: { cookie?: string; body?: unknown; origin?: string | null; csrf?: boolean; host?: string; ip?: string } = {}): Request {
  const headers: Record<string, string> = { "x-forge-remote": opts.ip ?? "203.0.113.7" };
  if (opts.body !== undefined) headers["content-type"] = "application/json";
  if (opts.cookie) headers.cookie = `${COOKIE}=${opts.cookie}`;
  if (opts.origin !== null) headers.origin = opts.origin ?? ORIGIN;
  if (opts.csrf !== false) headers["x-forge-csrf"] = "1";
  return new Request(`https://${opts.host ?? "forge.test"}${path}`, { method, headers, body: opts.body === undefined ? undefined : JSON.stringify(opts.body) });
}

async function login(token = APP_TOKEN, extra: Parameters<typeof web>[2] = {}): Promise<{ res: Response; cookie: string }> {
  const res = await handle(web("POST", "/auth/session", { body: { token }, ...extra }), h.ctx);
  const set = res.headers.get("set-cookie") ?? "";
  return { res, cookie: /__Host-forge_session=([^;]*)/.exec(set)?.[1] ?? "" };
}

describe("web sign-in", () => {
  it("exchanges the app token for a host-only, HttpOnly, Strict cookie and stores only its hash", async () => {
    const { res, cookie } = await login();
    expect(res.status).toBe(200);
    const set = res.headers.get("set-cookie")!;
    expect(set).toMatch(/^__Host-forge_session=/);
    for (const flag of ["HttpOnly", "Secure", "SameSite=Strict", "Path=/"]) expect(set).toContain(flag);
    expect(set).not.toMatch(/Domain=/i);
    expect(cookie.length).toBeGreaterThan(30);
    const rows = (await h.ctx.db.prepare("SELECT * FROM web_sessions").all<Record<string, string>>()).results;
    expect(rows).toHaveLength(1);
    expect(JSON.stringify(rows)).not.toContain(cookie);
    expect(rows[0].id_hash).toBe(createHash("sha256").update(cookie).digest("hex"));

    const me = await handle(web("GET", "/auth/me", { cookie }), h.ctx);
    expect(await me.json()).toEqual({ kind: "session" });
  });

  it("refuses a wrong token, a foreign origin and a missing CSRF header", async () => {
    expect((await login("wrong-token-wrong-token-wrong")).res.status).toBe(401);
    expect((await login(APP_TOKEN, { origin: "https://evil.test" })).res.status).toBe(403);
    expect((await login(APP_TOKEN, { csrf: false })).res.status).toBe(403);
    const audit = (await h.ctx.db.prepare("SELECT action FROM audit").all<{ action: string }>()).results.map((r) => r.action);
    expect(audit).toContain("auth.fail");
  });

  it("needs the CSRF header and the exact origin on cookie writes, not on reads; bearer is unchanged", async () => {
    const { cookie } = await login();
    const bot = { id: "bot_a", name: "A", role: "helper" };
    expect((await handle(web("PUT", "/bots/bot_a", { cookie, body: bot, csrf: false }), h.ctx)).status).toBe(403);
    expect((await handle(web("PUT", "/bots/bot_a", { cookie, body: bot, origin: "https://evil.test" }), h.ctx)).status).toBe(403);
    expect((await handle(web("PUT", "/bots/bot_a", { cookie, body: bot, origin: null }), h.ctx)).status).toBe(403);
    expect((await handle(web("PUT", "/bots/bot_a", { cookie, body: bot }), h.ctx)).status).toBe(200);
    expect((await handle(web("GET", "/bots", { cookie, csrf: false, origin: null }), h.ctx)).status).toBe(200);
    expect((await handle(req("PUT", "/bots/bot_b", { id: "bot_b", name: "B", role: "x" }), h.ctx)).status).toBe(200);
  });

  it("ends sessions on logout, on revoke, on expiry and when the app token changes", async () => {
    const a = await login();
    expect((await handle(web("POST", "/auth/logout", { cookie: a.cookie }), h.ctx)).headers.get("clear-site-data")).toContain("storage");
    expect((await handle(web("GET", "/auth/me", { cookie: a.cookie }), h.ctx)).status).toBe(401);

    const b = await login();
    const c = await login();
    const list = (await (await handle(web("GET", "/auth/sessions", { cookie: c.cookie }), h.ctx)).json()) as { id: string; current: boolean }[];
    expect(list).toHaveLength(2);
    expect(JSON.stringify(list)).not.toContain(b.cookie);
    const other = list.find((s) => !s.current)!;
    expect((await handle(web("DELETE", `/auth/sessions/${other.id}`, { cookie: c.cookie }), h.ctx)).status).toBe(200);
    expect((await handle(web("GET", "/auth/me", { cookie: b.cookie }), h.ctx)).status).toBe(401);

    await h.ctx.db.prepare("UPDATE web_sessions SET expires_at = ?").bind(new Date(Date.now() - 1000).toISOString()).run();
    expect((await handle(web("GET", "/auth/me", { cookie: c.cookie }), h.ctx)).status).toBe(401);

    const d = await login();
    h.ctx.env.APP_TOKEN = "a-brand-new-app-token-0123456789";
    expect((await handle(web("GET", "/auth/me", { cookie: d.cookie }), h.ctx)).status).toBe(401);
  });

  it("limits failed sign-ins per address", async () => {
    for (let i = 0; i < 10; i++) expect((await login("nope-nope-nope-nope-nope-nope", { ip: "198.51.100.1" })).res.status).toBe(401);
    expect((await login(APP_TOKEN, { ip: "198.51.100.1" })).res.status).toBe(429);
    expect((await login(APP_TOKEN, { ip: "198.51.100.2" })).res.status).toBe(200);
  });

  it("lets the terminal socket in with a session cookie only from this server's own page", async () => {
    const { cookie } = await login();
    const upgrade = (origin: string) => new Request("https://forge.test/chats/c/machine/terminal", { headers: { cookie: `${COOKIE}=${cookie}`, origin } });
    expect(await authorizeUpgrade(h.ctx, upgrade(ORIGIN))).toBe(true);
    expect(await authorizeUpgrade(h.ctx, upgrade("https://evil.test"))).toBe(false);
    expect(await authorizeUpgrade(h.ctx, new Request("https://forge.test/x", { headers: { authorization: `Bearer ${APP_TOKEN}` } }))).toBe(true);
  });
});

describe("previews", () => {
  it("live on their own address, which serves nothing else", async () => {
    h.ctx.env.PREVIEW_HOST = "preview.forge.test";
    const { cookie } = await login();
    expect((await handle(web("GET", "/bots", { cookie, host: "preview.forge.test" }), h.ctx)).status).toBe(404);
    expect((await handle(web("GET", "/app/", { host: "preview.forge.test" }), h.ctx)).status).toBe(404);
    const token = signPreview(h.ctx, "chat_x", 3000, Date.now() + 60_000);
    expect((await handle(web("GET", `/preview/${token}/`, { host: "forge.test" }), h.ctx)).status).toBe(404);
    const link = (await handle(req("POST", "/chats/chat_x/machine/preview", { port: 3000 }), h.ctx).then((r) => r.json()).catch(() => null)) as { url?: string } | null;
    if (link?.url) expect(link.url).toMatch(/^https:\/\/preview\.forge\.test\/preview\//);
  });
});

describe("static web app", () => {
  function build(): string {
    const dir = mkdtempSync(join(tmpdir(), "forge-web-"));
    mkdirSync(join(dir, "assets"));
    writeFileSync(join(dir, "index.html"), "<!doctype html><title>Forge</title>");
    writeFileSync(join(dir, "assets", "index-abc123.js"), "console.log(1)");
    writeFileSync(join(dir, "sw.js"), "self.x=1");
    writeFileSync(join(dir, "secret.env"), "NOPE=1");
    resetWebCache();
    h.ctx.env.WEB_DIR = dir;
    return dir;
  }

  it("serves built files with types, caching, ETags and a deep-link fallback, nothing else", async () => {
    build();
    const index = await handle(web("GET", "/app/"), h.ctx);
    expect(index.status).toBe(200);
    expect(index.headers.get("content-type")).toContain("text/html");
    expect(index.headers.get("cache-control")).toContain("no-cache");
    const csp = index.headers.get("content-security-policy")!;
    expect(csp).toContain("script-src 'self'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(index.headers.get("x-content-type-options")).toBe("nosniff");

    const js = await handle(web("GET", "/app/assets/index-abc123.js"), h.ctx);
    expect(js.headers.get("content-type")).toContain("text/javascript");
    expect(js.headers.get("cache-control")).toContain("immutable");
    const etag = js.headers.get("etag")!;
    const again = await handle(new Request("https://forge.test/app/assets/index-abc123.js", { headers: { "if-none-match": etag } }), h.ctx);
    expect(again.status).toBe(304);

    expect((await handle(web("GET", "/app/sw.js"), h.ctx)).headers.get("service-worker-allowed")).toBe("/app/");
    const deep = await handle(web("GET", "/app/chats/chat_1"), h.ctx);
    expect(deep.status).toBe(200);
    expect(await deep.text()).toContain("<title>Forge");
    expect((await handle(web("GET", "/app/assets/missing.js"), h.ctx)).status).toBe(404);
    expect((await handle(web("GET", "/app/secret.env"), h.ctx)).status).toBe(404);
    for (const p of ["/app/assets/..%2f..%2fpackage.json", "/app/%2e%2e/%2e%2e/package.json", "/app/../package.json"]) {
      const r = await handle(web("GET", p), h.ctx);
      expect(await r.text()).not.toContain('"name": "forge-server"');
    }
    const root = await handle(web("GET", "/"), h.ctx);
    expect(root.status).toBe(302);
    expect(root.headers.get("location")).toBe("/app/");
  });

  it("explains when the app isn't built", async () => {
    resetWebCache();
    h.ctx.env.WEB_DIR = join(tmpdir(), "forge-no-such-web-dir");
    const r = await handle(web("GET", "/app/"), h.ctx);
    expect(r.status).toBe(404);
  });
});
