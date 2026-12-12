import { createHash } from "node:crypto";
import { type IncomingMessage, type Server, type ServerResponse, createServer, request as httpRequest } from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { sendResponse, toRequest } from "../src/main.ts";
import { OFFICE_COOKIE, OFFICE_TIMEOUTS, upstreamPath } from "../src/office.ts";
import { COOKIE as FORGE_COOKIE, authOf, authorizeUpgrade } from "../src/websession.ts";
import { APP_TOKEN, type Harness, makeHarness, until } from "./helpers.ts";

/**
 * F12, the Office gateway: /office/api/* on Forge is forwarded to a fake Desk API on 127.0.0.1.
 * Some tests call handle() directly; the streaming ones go through a real Forge listener (main.ts's
 * toRequest/sendResponse), so what the browser would see is what is asserted.
 */

const ORIGIN = "https://forge.test";
const OFFICE = `${OFFICE_COOKIE}=s3ss10n-value_ok`;

interface Seen {
  method: string;
  url: string;
  headers: IncomingMessage["headers"];
  bytes: number;
  sha: string;
  aborted: boolean;
}

type DeskHandler = (q: IncomingMessage, r: ServerResponse, seen: Seen) => unknown;

let h: Harness;
let desk: { server: Server; url: string; seen: Seen[]; handler: DeskHandler };
const servers: Server[] = [];

async function listen(server: Server): Promise<string> {
  servers.push(server);
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}

/** The fake Desk API: records every request (headers, body size and hash) and hands it to the current handler. */
async function fakeDesk(): Promise<typeof desk> {
  const d = { seen: [] as Seen[], handler: ((_q, r) => r.end("{}")) as DeskHandler } as typeof desk;
  d.server = createServer((q, r) => {
    const s: Seen = { method: q.method ?? "", url: q.url ?? "", headers: q.headers, bytes: 0, sha: "", aborted: false };
    d.seen.push(s);
    const hash = createHash("sha256");
    q.on("data", (c: Buffer) => {
      s.bytes += c.length;
      hash.update(c);
    });
    q.on("aborted", () => (s.aborted = true));
    q.on("error", () => (s.aborted = true));
    q.on("end", () => (s.sha = hash.digest("hex")));
    void d.handler(q, r, s);
  });
  d.url = await listen(d.server);
  return d;
}

/** A real Forge listener in front of handle(), as main.ts runs it. */
async function forgeFront(): Promise<string> {
  const server = createServer(async (q, r) => {
    const request = toRequest(q, r, `http://${q.headers.host ?? "localhost"}`);
    await sendResponse(r, await handle(request, h.ctx));
  });
  server.requestTimeout = 0;
  return listen(server);
}

function officeReq(method: string, path: string, init: { headers?: Record<string, string>; body?: string | Uint8Array | ReadableStream<Uint8Array> } = {}): Request {
  return new Request(`${ORIGIN}${path}`, { method, headers: init.headers, body: init.body, duplex: "half" } as RequestInit);
}

/** A request body of `total` bytes in chunks of `chunk`, produced only as fast as it is read. */
function slowBody(total: number, chunk: number): { stream: ReadableStream<Uint8Array>; sent: () => number; cancelled: () => boolean } {
  let sent = 0;
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>({
    pull(c) {
      if (sent >= total) return c.close();
      const n = Math.min(chunk, total - sent);
      sent += n;
      c.enqueue(new Uint8Array(n).fill(0x61));
    },
    cancel() {
      cancelled = true;
    },
  });
  return { stream, sent: () => sent, cancelled: () => cancelled };
}

beforeEach(async () => {
  h = makeHarness();
  desk = await fakeDesk();
  h.ctx.env.DESK_URL = desk.url;
  h.ctx.env.PUBLIC_URL = "https://forge.test";
  OFFICE_TIMEOUTS.headersMs = 60_000;
});

afterEach(async () => {
  for (const s of servers.splice(0)) {
    s.closeAllConnections();
    await new Promise((r) => s.close(r));
  }
});

describe("Office gateway: separation from Forge's own sign-in", () => {
  it("an Office session opens no Forge route", async () => {
    const cookie = { cookie: OFFICE, origin: ORIGIN, "x-forge-csrf": "1", "content-type": "application/json" };
    const forgeRoutes: [string, string][] = [
      ["GET", "/health"],
      ["GET", "/auth/me"],
      ["GET", "/auth/sessions"],
      ["GET", "/chats"],
      ["GET", "/events"],
      ["GET", "/approvals"],
      ["GET", "/settings/provider"],
      ["GET", "/audit"],
      ["POST", "/auth/logout"],
      ["PUT", "/settings/provider"],
      ["POST", "/routines"],
    ];
    for (const [method, path] of forgeRoutes) {
      const res = await handle(officeReq(method, path, { headers: cookie, body: method === "GET" ? undefined : "{}" }), h.ctx);
      expect(res.status, `${method} ${path}`).toBe(401);
    }
    expect(await authOf(h.ctx, officeReq("GET", "/chats", { headers: cookie }))).toBeNull();
    expect(await authorizeUpgrade(h.ctx, officeReq("GET", "/chats/x/machine/terminal", { headers: cookie }))).toBe(false);
    expect(desk.seen).toHaveLength(0);
  });

  it("Forge's operator token and Forge cookie reach the Desk API as nothing", async () => {
    desk.handler = (q, r) => {
      const ok = String(q.headers.cookie ?? "").includes(OFFICE_COOKIE);
      r.writeHead(ok ? 200 : 401, { "content-type": "application/json" });
      r.end(JSON.stringify(ok ? { sub: "usr_1" } : { error: "unauthenticated" }));
    };
    const res = await handle(officeReq("GET", "/office/api/v1/me", { headers: { authorization: `Bearer ${APP_TOKEN}`, cookie: `${FORGE_COOKIE}=forge-session-value` } }), h.ctx);
    expect(res.status).toBe(401);
    const seen = desk.seen[0];
    expect(seen.url).toBe("/api/v1/me");
    expect(seen.headers.authorization).toBeUndefined();
    expect(seen.headers.cookie).toBeUndefined();
  });

  it("passes only the Office cookie up, and only the Office cookie back down", async () => {
    desk.handler = (_q, r) => {
      r.setHeader("set-cookie", [
        `${OFFICE_COOKIE}=new; Path=/; HttpOnly; Secure; SameSite=Strict`,
        `${FORGE_COOKIE}=hijack; Path=/; HttpOnly; Secure`,
        "tracker=1; Path=/",
      ]);
      r.writeHead(200, { "content-type": "application/json", "clear-site-data": '"storage"', "service-worker-allowed": "/", "access-control-allow-origin": "*", "x-internal": "desk-1" });
      r.end("{}");
    };
    const res = await handle(
      officeReq("POST", "/office/api/v1/auth/logout", {
        headers: { cookie: `${FORGE_COOKIE}=forge-value; other=1; ${OFFICE}; theme=dark`, origin: ORIGIN, "x-forge-csrf": "1", "content-type": "application/json" },
        body: "{}",
      }),
      h.ctx,
    );
    expect(res.status).toBe(200);
    expect(desk.seen[0].headers.cookie).toBe(OFFICE);
    expect(res.headers.getSetCookie()).toEqual([`${OFFICE_COOKIE}=new; Path=/; HttpOnly; Secure; SameSite=Strict`]);
    for (const hdr of ["clear-site-data", "service-worker-allowed", "access-control-allow-origin", "x-internal"]) expect(res.headers.get(hdr), hdr).toBeNull();
  });
});

describe("Office gateway: header allowlists", () => {
  it("forwards only allowlisted request headers, and sets the forwarding headers itself", async () => {
    h.ctx.env.PUBLIC_URL = "https://forge.test"; // as configured in the package; it wins over a client's X-Forwarded-Host
    await handle(
      officeReq("PATCH", "/office/api/v1/desks/dsk_1?x=1&y=two", {
        headers: {
          accept: "application/json",
          "accept-language": "fa",
          "content-type": "application/json",
          "if-match": '"v3"',
          "x-forge-csrf": "1",
          origin: ORIGIN,
          "user-agent": "test-agent",
          authorization: "Basic eDp5",
          "x-forwarded-for": "6.6.6.6",
          "x-forwarded-host": "evil.example",
          "x-forge-remote": "10.0.0.9",
          "x-custom": "nope",
          "accept-encoding": "gzip",
          referer: "https://forge.test/app/office",
        },
        body: JSON.stringify({ name: "x" }),
      }),
      h.ctx,
    );
    const s = desk.seen[0];
    expect(s.method).toBe("PATCH");
    expect(s.url).toBe("/api/v1/desks/dsk_1?x=1&y=two");
    const hd = s.headers;
    expect(hd.accept).toBe("application/json");
    expect(hd["accept-language"]).toBe("fa");
    expect(hd["if-match"]).toBe('"v3"');
    expect(hd["x-forge-csrf"]).toBe("1");
    expect(hd.origin).toBe(ORIGIN);
    expect(hd["user-agent"]).toBe("test-agent");
    expect(hd["accept-encoding"]).toBe("identity");
    // what Forge determined (main.ts sets x-forge-remote from the socket); the client's X-Forwarded-For is ignored
    expect(hd["x-forwarded-for"]).toBe("10.0.0.9");
    expect(hd["x-forwarded-host"]).toBe("forge.test");
    expect(hd["x-forwarded-proto"]).toBe("https");
    for (const gone of ["authorization", "x-forge-remote", "x-custom", "referer", "cookie"]) expect(hd[gone], gone).toBeUndefined();
  });

  it("copies only allowlisted response headers, rewrites Location under /office/api/, and hardens the response", async () => {
    desk.handler = (q, r) => {
      const loc = q.url === "/api/v1/a" ? "/api/v1/desks/dsk_9" : q.url === "/api/v1/b" ? "https://elsewhere.example/x" : "/mcp";
      r.writeHead(201, { "content-type": "application/json", "content-length": "11", etag: '"e1"', location: loc, "retry-after": "3", server: "uvicorn", "x-powered-by": "desk", "content-security-policy": "default-src *" });
      r.end('{"ok":true}');
    };
    const a = await handle(officeReq("POST", "/office/api/v1/a", { body: "{}" }), h.ctx);
    expect(a.status).toBe(201);
    expect(a.headers.get("location")).toBe("/office/api/v1/desks/dsk_9");
    expect(a.headers.get("etag")).toBe('"e1"');
    expect(a.headers.get("retry-after")).toBe("3");
    expect(a.headers.get("content-length")).toBe("11");
    expect(a.headers.get("server")).toBeNull();
    expect(a.headers.get("x-powered-by")).toBeNull();
    expect(a.headers.get("content-security-policy")).toBe("default-src 'none'; frame-ancestors 'none'; sandbox");
    expect(a.headers.get("x-content-type-options")).toBe("nosniff");
    expect(a.headers.get("cache-control")).toBe("no-store");
    expect(await a.json()).toEqual({ ok: true });
    expect((await handle(officeReq("POST", "/office/api/v1/b", { body: "{}" }), h.ctx)).headers.get("location")).toBeNull();
    expect((await handle(officeReq("POST", "/office/api/v1/c", { body: "{}" }), h.ctx)).headers.get("location")).toBeNull();
  });
});

describe("Office gateway: paths", () => {
  it("refuses traversal, encoded slashes and anything outside /api/ on the Desk API", async () => {
    const refused = [
      "/office/api/v1/%2e%2e%2fmcp",
      "/office/api/v1/..%2Fmcp",
      "/office/api/v1/..%5Cmcp",
      "/office/api/v1%2F..%2F..%2Fmcp",
      "/office/api/v1/%252e%252e/mcp",
      "/office/api/v1/desks/%00",
      "/office/api/v1//desks",
      "/office/api/v1/desks;x=..",
      "/office/api/v1/%zz",
      "/office/api/v1/...",
    ];
    for (const p of refused) {
      const res = await handle(officeReq("GET", p), h.ctx);
      expect(res.status, p).toBe(400);
    }
    // dot segments the URL parser resolves never reach the gateway at all
    for (const p of ["/office/api/../../health", "/office/api/v1/../../app", "/office/api/%2e%2e/%2e%2e/mcp", "/office/api/%2e%2e"]) {
      const res = await handle(officeReq("GET", p), h.ctx);
      expect([401, 404, 200, 302].includes(res.status), p).toBe(true);
    }
    expect(desk.seen).toHaveLength(0);
    expect(upstreamPath("/office/api/v1/desks/dsk_1/files/fil_2/sheets/0/cells")).toBe("/api/v1/desks/dsk_1/files/fil_2/sheets/0/cells");
    expect(upstreamPath("/office/apiv1")).toBeNull();
  });

  it("keeps a path prefix in FORGE_DESK_URL and stays under it", async () => {
    h.ctx.env.DESK_URL = `${desk.url}/desk/`;
    const res = await handle(officeReq("GET", "/office/api/v1/health"), h.ctx);
    expect(res.status).toBe(200);
    expect(desk.seen[0].url).toBe("/desk/api/v1/health");
  });
});

describe("Office gateway: streaming", () => {
  it("delivers server-sent events chunk by chunk, as the Desk API writes them", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const writes: number[] = [];
    let upstreamClosed = false;
    desk.handler = async (q, r) => {
      q.on("close", () => (upstreamClosed = true));
      r.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
      r.write("id: 1\ndata: {\"seq\":1}\n\n");
      writes.push(Date.now());
      await gate; // the second event is written only after the client has received the first
      r.write("id: 2\ndata: {\"seq\":2}\n\n");
      writes.push(Date.now());
    };
    const front = await forgeFront();
    const ac = new AbortController();
    const res = await fetch(`${front}/office/api/v1/desks/dsk_1/events/stream`, { headers: { cookie: OFFICE, accept: "text/event-stream", "last-event-id": "0" }, signal: ac.signal });
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/event-stream");
    expect(res.headers.get("x-accel-buffering")).toBe("no");
    expect(desk.seen[0].headers["last-event-id"]).toBe("0");
    const reader = res.body!.getReader();
    const dec = new TextDecoder();
    let text = "";
    while (!text.includes('{"seq":1}')) text += dec.decode((await reader.read()).value);
    const firstAt = Date.now();
    expect(text).not.toContain('{"seq":2}');
    expect(writes).toHaveLength(1); // a buffering gateway would have hung here: event 2 waits for event 1 to arrive
    release();
    while (!text.includes('{"seq":2}')) text += dec.decode((await reader.read()).value);
    expect(writes).toHaveLength(2);
    expect(writes[1]).toBeGreaterThanOrEqual(firstAt);
    expect(text.indexOf('{"seq":1}')).toBeLessThan(text.indexOf('{"seq":2}'));
    // the browser leaving closes the stream on the Desk API too
    ac.abort();
    await until(() => upstreamClosed);
  });

  it("streams an upload under the cap through intact", async () => {
    h.ctx.env.OFFICE_MAX_UPLOAD_MB = "3";
    desk.handler = (q, r) => q.on("end", () => r.end(JSON.stringify({ ok: true })));
    const total = 2 * 1024 * 1024 + 123;
    const data = new Uint8Array(total).map((_, i) => i % 251);
    const front = await forgeFront();
    const res = await fetch(`${front}/office/api/v1/desks/dsk_1/library/upload`, { method: "POST", headers: { cookie: OFFICE, "content-type": "application/octet-stream" }, body: data });
    expect(res.status).toBe(200);
    await until(() => desk.seen[0]?.sha !== "");
    expect(desk.seen[0].bytes).toBe(total);
    expect(desk.seen[0].headers["content-length"]).toBe(String(total));
    expect(desk.seen[0].sha).toBe(createHash("sha256").update(data).digest("hex"));
  });

  it("refuses an oversized upload while it streams; the Desk API receives less than the cap", async () => {
    h.ctx.env.OFFICE_MAX_UPLOAD_MB = "1";
    const cap = 1024 * 1024;
    desk.handler = (q, r) => q.on("end", () => r.end("{}"));
    const body = slowBody(5 * cap, 100_000);
    const res = await handle(officeReq("POST", "/office/api/v1/desks/dsk_1/library/upload", { headers: { cookie: OFFICE, "content-type": "application/octet-stream" }, body: body.stream }), h.ctx);
    expect(res.status).toBe(413);
    expect(((await res.json()) as { error: string }).error).toMatch(/too large/);
    await until(() => desk.seen.length === 1 && (desk.seen[0].aborted || desk.seen[0].sha !== ""));
    expect(desk.seen[0].bytes).toBeLessThan(cap);
    expect(desk.seen[0].aborted).toBe(true);
    // the rest of the client's body is discarded up to the cap again, then the connection is dropped
    await until(() => body.cancelled());
    expect(body.sent()).toBeLessThanOrEqual(2 * cap + 300_000);
  });

  it("refuses an oversized upload over real HTTP, sent without a length", async () => {
    h.ctx.env.OFFICE_MAX_UPLOAD_MB = "1";
    const cap = 1024 * 1024;
    desk.handler = (q, r) => q.on("end", () => r.end("{}"));
    const front = await forgeFront();
    // a plain HTTP/1.1 client that keeps uploading until the server answers (as a browser does)
    const status = await new Promise<number | "reset">((resolve) => {
      const u = new URL(`${front}/office/api/v1/desks/dsk_1/library/upload`);
      const out = httpRequest({ host: u.hostname, port: u.port, path: u.pathname, method: "POST", headers: { cookie: OFFICE, "content-type": "application/octet-stream" } });
      let stop = false;
      out.on("response", (res) => {
        stop = true;
        resolve(res.statusCode ?? 0);
        out.destroy();
      });
      out.on("error", () => resolve("reset"));
      const chunk = Buffer.alloc(100_000, 0x61);
      let sent = 0;
      const pump = () => {
        while (!stop && sent < 8 * cap) {
          sent += chunk.length;
          if (!out.write(chunk)) return void out.once("drain", pump);
        }
        if (!stop) out.end();
      };
      pump();
    });
    expect(status).toBe(413);
    await until(() => desk.seen.length === 1 && (desk.seen[0].aborted || desk.seen[0].sha !== ""));
    expect(desk.seen[0].bytes).toBeLessThan(cap);
    expect(desk.seen[0].aborted).toBe(true);
  });

  it("refuses a declared length over the cap without contacting the Desk API", async () => {
    h.ctx.env.OFFICE_MAX_UPLOAD_MB = "1";
    const res = await handle(officeReq("POST", "/office/api/v1/desks/dsk_1/library/upload", { headers: { "content-length": String(2 * 1024 * 1024), "content-type": "application/octet-stream" }, body: "x" }), h.ctx);
    expect(res.status).toBe(413);
    expect(desk.seen).toHaveLength(0);
  });
});

describe("Office gateway: the Desk API down or slow", () => {
  it("gives a plain 502 when nothing answers, without saying where it looked", async () => {
    const closed = createServer();
    const url = await listen(closed);
    servers.pop();
    await new Promise((r) => closed.close(r));
    h.ctx.env.DESK_URL = url;
    const res = await handle(officeReq("GET", "/office/api/v1/me", { headers: { cookie: OFFICE } }), h.ctx);
    expect(res.status).toBe(502);
    const text = await res.text();
    expect(text).not.toContain("127.0.0.1");
    expect(text).not.toContain(new URL(url).port);
    expect(text).not.toMatch(/ECONNREFUSED|fetch failed/i);
    expect(JSON.parse(text)).toEqual({ error: "the Office service is not answering" });
  });

  it("gives a plain 504 when the Desk API does not start answering in time", async () => {
    OFFICE_TIMEOUTS.headersMs = 150;
    desk.handler = () => undefined; // never answers
    const res = await handle(officeReq("GET", "/office/api/v1/me"), h.ctx);
    expect(res.status).toBe(504);
    expect(await res.json()).toEqual({ error: "the Office service took too long to answer" });
  });

  it("answers 503 when Office is not set up", async () => {
    h.ctx.env.DESK_URL = undefined;
    const res = await handle(officeReq("GET", "/office/api/v1/me"), h.ctx);
    expect(res.status).toBe(503);
  });

  it("refuses without FORGE_PUBLIC_URL instead of trusting a client's X-Forwarded-Host", async () => {
    h.ctx.env.PUBLIC_URL = undefined;
    const res = await handle(
      officeReq("GET", "/office/api/v1/me", { headers: { "x-forwarded-host": "evil.test", "x-forwarded-proto": "https" } }),
      h.ctx,
    );
    expect(res.status).toBe(503);
    expect(desk.seen).toHaveLength(0);
  });

  it("passes the Desk API's own error statuses through unchanged", async () => {
    desk.handler = (_q, r) => {
      r.writeHead(412, { "content-type": "application/json" });
      r.end('{"reason":"etag_mismatch"}');
    };
    const res = await handle(officeReq("PUT", "/office/api/v1/desks/dsk_1/roles", { headers: { "if-match": '"old"' }, body: "{}" }), h.ctx);
    expect(res.status).toBe(412);
    expect(await res.json()).toEqual({ reason: "etag_mismatch" });
  });
});
