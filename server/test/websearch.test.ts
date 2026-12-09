import { type IncomingMessage, type Server, type ServerResponse, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { memberAgents } from "../src/agents.ts";
import { type LaneTransport, type ModelReply, type Msg, requestBody, setLaneTransport, withoutServerTools } from "../src/chatlane.ts";
import { WEB_TOOL_NAMES, forgeTools } from "../src/forgetools.ts";
import { handle } from "../src/index.ts";
import { UNTRUSTED_NOTE, WebError, crawlSite, formatHits, formatPage, publicLookup, readPage, search, setWebTestOptions } from "../src/websearch.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

/**
 * The server's own web search: SearXNG for search, Crawl4AI for pages, both faked here on 127.0.0.1.
 * Pages may be read only from public addresses; the fake page server is allowed by its port alone.
 */

interface Seen {
  method: string;
  path: string;
  query: URLSearchParams;
  headers: IncomingMessage["headers"];
  body: any;
}

async function fakeServer(fn: (s: Seen, res: ServerResponse) => void): Promise<{ server: Server; url: string; port: number; seen: Seen[] }> {
  const seen: Seen[] = [];
  const server = createServer((r, res) => {
    let raw = "";
    r.on("data", (c) => (raw += c));
    r.on("end", () => {
      const u = new URL(r.url ?? "/", "http://x");
      const s: Seen = { method: r.method ?? "GET", path: u.pathname, query: u.searchParams, headers: r.headers, body: raw ? JSON.parse(raw) : undefined };
      seen.push(s);
      fn(s, res);
    });
  });
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  const port = (server.address() as AddressInfo).port;
  return { server, url: `http://127.0.0.1:${port}`, port, seen };
}

const json = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
};

let searx: Awaited<ReturnType<typeof fakeServer>>;
let crawler: Awaited<ReturnType<typeof fakeServer>>;
let pages: Awaited<ReturnType<typeof fakeServer>>;
let crawlerDown = false;
let longPage = false;
let h: Harness;

// every name resolves to a public address, except these
const resolve = async (host: string) => (host === "intranet.example" ? ["10.0.0.5"] : host === "meta.example" ? ["169.254.169.254"] : ["93.184.216.34"]);

beforeAll(async () => {
  searx = await fakeServer((s, res) => {
    if (s.path !== "/search") return json(res, 404, {});
    json(res, 200, {
      query: s.query.get("q"),
      results: [
        { title: "Hetzner opens a new region", url: "https://news.example/one", content: "  The   cloud provider  announced... ", engine: "duckduckgo", publishedDate: "2026-12-08T10:00:00" },
        { title: "Duplicate", url: "https://news.example/one", content: "same link again", engines: ["brave"] },
        { title: "Pricing changes", url: "https://news.example/two", content: "", engines: ["brave", "bing"] },
      ],
    });
  });
  crawler = await fakeServer((s, res) => {
    if (s.path === "/health") return json(res, 200, { status: "ok" });
    if (s.headers.authorization !== "Bearer crawl-token") return json(res, 401, { detail: "bad token" });
    if (crawlerDown) return json(res, 500, { detail: "browser crashed" });
    if (s.path === "/md") {
      const md = longPage ? `# Long read\n\n${"word ".repeat(12_000)}` : `# ${s.body.url} title\n\nThe page text.`;
      return json(res, 200, { url: s.body.url, filter: "fit", markdown: md, success: true });
    }
    if (s.path === "/crawl") {
      return json(res, 200, {
        success: true,
        results: [
          { url: "https://docs.example/", success: true, markdown: { raw_markdown: "# Docs home\nraw", fit_markdown: "# Docs home\nfit" } },
          { url: "https://docs.example/guide", success: true, markdown: "x".repeat(9000) },
          { url: "https://docs.example/broken", success: false, markdown: null },
        ],
      });
    }
    json(res, 404, {});
  });
  pages = await fakeServer((s, res) => {
    if (s.path === "/start") {
      res.writeHead(302, { location: "/article" });
      return res.end();
    }
    if (s.path === "/article") {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      return res.end(
        "<html><head><title>An &amp; article</title><style>.x{}</style></head><body><script>alert(1)</script><h1>Heading</h1><p>First&nbsp;paragraph.</p><ul><li>one</li><li>two</li></ul></body></html>",
      );
    }
    if (s.path === "/to-metadata") {
      res.writeHead(301, { location: "http://169.254.169.254/latest/meta-data/" });
      return res.end();
    }
    if (s.path === "/to-local") {
      res.writeHead(302, { location: "http://127.0.0.1:1/" });
      return res.end();
    }
    if (s.path === "/image") {
      res.writeHead(200, { "content-type": "image/png" });
      return res.end("png");
    }
    res.writeHead(404).end();
  });
});
afterAll(async () => {
  for (const s of [searx, crawler, pages]) await new Promise((ok) => s.server.close(ok));
});

beforeEach(() => {
  h = makeHarness();
  h.ctx.env.SEARXNG_URL = searx.url;
  h.ctx.env.CRAWL4AI_URL = crawler.url;
  h.ctx.env.CRAWL4AI_API_TOKEN = "crawl-token";
  setWebTestOptions({ resolve, privatePorts: [pages.port] });
  crawlerDown = false;
  longPage = false;
  for (const s of [searx, crawler, pages]) s.seen.length = 0;
});
afterEach(async () => {
  setLaneTransport(null);
  setWebTestOptions(null);
  await h.settle();
});

describe("search", () => {
  it("asks SearXNG for JSON and keeps distinct results", async () => {
    const hits = await search(h.ctx.env, { query: "hetzner news", timeRange: "week" });
    const q = searx.seen[0].query;
    expect(q.get("q")).toBe("hetzner news");
    expect(q.get("format")).toBe("json");
    expect(q.get("time_range")).toBe("week");
    expect(hits.map((x) => x.url)).toEqual(["https://news.example/one", "https://news.example/two"]);
    expect(hits[0]).toMatchObject({ snippet: "The cloud provider announced...", engine: "duckduckgo", published: "2026-12-08" });
    expect(hits[1].engine).toBe("brave");

    const text = formatHits("hetzner news", hits);
    expect(text).toContain('Results for "hetzner news"');
    expect(text).toContain("1. Hetzner opens a new region\n   https://news.example/one");
    expect(text).toContain("read_page");
    expect(formatHits("zzz", [])).toContain("No results");

    await search(h.ctx.env, { query: "any time", timeRange: "any" });
    expect(searx.seen[1].query.has("time_range")).toBe(false);
  });

  it("says plainly when the search service is down or the query is empty", async () => {
    await expect(search(h.ctx.env, { query: "  " })).rejects.toThrow("needs a query");
    await expect(search({ ...h.ctx.env, SEARXNG_URL: "http://127.0.0.1:1" }, { query: "x" })).rejects.toThrow(/unavailable/);
  });
});

describe("reading pages", () => {
  it("reads through Crawl4AI with its token, and cuts long pages", async () => {
    const page = await readPage(h.ctx.env, "https://blog.example/post");
    expect(crawler.seen[0].path).toBe("/md");
    expect(crawler.seen[0].headers.authorization).toBe("Bearer crawl-token");
    expect(crawler.seen[0].body).toEqual({ url: "https://blog.example/post", f: "fit", c: "0" });
    expect(page).toMatchObject({ url: "https://blog.example/post", title: "https://blog.example/post title", via: "crawl4ai", truncated: false });
    expect(formatPage(page).startsWith(UNTRUSTED_NOTE)).toBe(true);

    // the same page again comes from the cache
    await readPage(h.ctx.env, "https://blog.example/post");
    expect(crawler.seen).toHaveLength(1);

    longPage = true;
    const long = await readPage(h.ctx.env, "https://blog.example/long");
    expect(long.truncated).toBe(true);
    expect(long.markdown.length).toBe(40_000);
    expect(formatPage(long)).toContain("The page continues");
  });

  it("refuses local, private and metadata addresses, other schemes and credentials", async () => {
    for (const bad of [
      "http://127.0.0.1:8787/health",
      "http://169.254.169.254/latest/meta-data/",
      "http://[::1]/",
      "http://localhost:8796/_update/status",
      "http://forge.internal/",
      "http://intranet.example/wiki",
      "http://meta.example/",
      "file:///etc/passwd",
      "ftp://files.example/x",
      "https://user:secret@blog.example/",
      "not a url",
    ]) {
      await expect(readPage(h.ctx.env, bad), bad).rejects.toBeInstanceOf(WebError);
    }
    await expect(crawlSite(h.ctx.env, { url: "http://10.1.2.3/" })).rejects.toThrow(/private or local/);
    expect(crawler.seen).toHaveLength(0);
  });

  it("falls back to a plain download that follows redirects but re-checks each one", async () => {
    crawlerDown = true;
    const page = await readPage(h.ctx.env, `${pages.url}/start`);
    expect(page).toMatchObject({ url: `${pages.url}/article`, title: "An & article", via: "fetch" });
    expect(page.markdown).toContain("# Heading");
    expect(page.markdown).toContain("# Heading\n\nFirst paragraph.");
    expect(page.markdown).toContain("- one\n- two");
    expect(page.markdown).not.toContain("alert");

    await expect(readPage(h.ctx.env, `${pages.url}/to-metadata`)).rejects.toThrow(/private or local/);
    await expect(readPage(h.ctx.env, `${pages.url}/to-local`)).rejects.toThrow(/private or local/);
    await expect(readPage(h.ctx.env, `${pages.url}/image`)).rejects.toThrow(/not a text page/);
  });

  it("refuses a name that resolves to a private address when it connects (DNS rebinding)", async () => {
    const err = await new Promise<NodeJS.ErrnoException | null>((ok) => publicLookup("localhost", { all: true }, (e) => ok(e)));
    expect(err?.code).toBe("EPRIVATE");
  });
});

describe("crawling a site", () => {
  it("sends a same-site deep crawl with clamped limits and cuts each page", async () => {
    const c = await crawlSite(h.ctx.env, { url: "https://docs.example/", maxPages: 500, maxDepth: 9 });
    const body = crawler.seen[0].body;
    expect(crawler.seen[0].path).toBe("/crawl");
    expect(body.urls).toEqual(["https://docs.example/"]);
    const strategy = body.crawler_config.params.deep_crawl_strategy;
    expect(strategy.type).toBe("BFSDeepCrawlStrategy");
    expect(strategy.params).toMatchObject({ max_pages: 20, max_depth: 2, include_external: false });
    expect(strategy.params.filter_chain.params.filters[0]).toEqual({ type: "DomainFilter", params: { allowed_domains: ["docs.example"] } });
    expect(c.pages.map((p) => p.url)).toEqual(["https://docs.example/", "https://docs.example/guide"]);
    expect(c.pages[0].markdown).toBe("# Docs home\nfit");
    expect(c.pages[1].markdown.length).toBe(4000);
  });
});

describe("bots use the server's web tools", () => {
  const bot = { id: "b", name: "B", emoji: "🔎", role: "researcher", instructions: "", mode: "fast" as const, machine: "off" as const, webSearch: true };
  const chat = { id: "c", title: "c", botIds: ["b"], isGroup: false, effectiveLeadId: "b" } as never;

  it("chat: three client tools replace the provider's web search, and old server-tool turns become text", () => {
    const names = (b: Record<string, any>) => (b.tools as { name?: string; type?: string }[]).map((t) => t.name ?? t.type);
    const on = requestBody(bot, chat, [bot], [{ role: "user", content: [{ type: "text", text: "hi" }] }]);
    expect(names(on)).toEqual(expect.arrayContaining(["web_search", "read_page", "crawl_site"]));
    expect(JSON.stringify(on.tools)).not.toContain("web_search_2026");
    const off = requestBody({ ...bot, webSearch: false }, chat, [bot], [{ role: "user", content: [{ type: "text", text: "hi" }] }]);
    expect(names(off)).not.toContain("web_search");

    const old: Msg[] = [
      { role: "user", content: [{ type: "text", text: "news?" }] },
      {
        role: "assistant",
        content: [
          { type: "server_tool_use", id: "srvtoolu_1", name: "web_search", input: { query: "hetzner" } },
          { type: "web_search_tool_result", tool_use_id: "srvtoolu_1", content: [{ type: "web_search_result", title: "Hetzner", url: "https://hetzner.example/", encrypted_content: "zzz" }] },
          { type: "text", text: "Here is what I found." },
        ],
      },
    ];
    const replay = withoutServerTools(old);
    expect(replay[0]).toBe(old[0]);
    expect(replay[1].content).toEqual([
      { type: "text", text: "[Searched the web for: hetzner]" },
      { type: "text", text: "[Results:\n- Hetzner: https://hetzner.example/]" },
      { type: "text", text: "Here is what I found." },
    ]);
    expect(JSON.stringify(requestBody(bot, chat, [bot], [...old, { role: "user", content: [{ type: "text", text: "more" }] }]).messages)).not.toContain("server_tool_use");
  });

  it("chat: a web_search call returns real results to the model", async () => {
    await handle(req("PUT", "/bots/bot_w", { id: "bot_w", name: "Wes", emoji: "🔎", role: "researcher", mode: "fast", machine: "off", webSearch: true }), h.ctx);
    await handle(req("PUT", "/chats/chat_w", { id: "chat_w", title: "Research", botIds: ["bot_w"] }), h.ctx);
    const bodies: Record<string, any>[] = [];
    const transport: LaneTransport = async (_ctx, body, onText): Promise<ModelReply> => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      if (bodies.length === 1) {
        return {
          message: { role: "assistant", content: [{ type: "tool_use", id: "toolu_1", name: "web_search", input: { query: "hetzner news", time_range: "week" } }] } as Msg,
          stopReason: "tool_use",
          model: "m",
          inputTokens: 1,
          outputTokens: 1,
        };
      }
      onText("Found it.");
      return { message: { role: "assistant", content: [{ type: "text", text: "Found it." }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
    };
    setLaneTransport(transport);
    expect((await handle(req("POST", "/chats/chat_w/messages", { clientId: "client-web-1", text: "what's new at hetzner?" }), h.ctx)).status).toBe(202);
    await until(async () => bodies.length === 2);
    const results = JSON.stringify(bodies[1].messages.at(-1));
    expect(results).toContain("tool_result");
    expect(results).toContain("https://news.example/one");
    expect(searx.seen[0].query.get("time_range")).toBe("week");
    await until(async () => {
      const t = (await (await handle(req("GET", "/chats/chat_w/thread"), h.ctx)).json()) as { status: { running?: string; queued: string[] } };
      return !t.status.running && !t.status.queued.length;
    });
  });

  it("runs: the forge web tools appear only with web search on; Claude Code's own are always off", async () => {
    const base = { runId: "run_x", chatId: "c1", botName: "Builder", soloBotId: "b1" };
    expect(forgeTools(h.ctx, base).map((t) => t.name)).not.toContain("web_search");
    const tools = forgeTools(h.ctx, { ...base, web: true });
    expect(tools.map((t) => t.name)).toEqual(expect.arrayContaining(["web_search", "read_page", "crawl_site"]));

    const call = (name: string, args: Record<string, unknown>) => tools.find((t) => t.name === name)!.handler(args as never, {}) as Promise<{ content: { text: string }[]; isError?: boolean }>;
    expect((await call("web_search", { query: "hetzner news" })).content[0].text).toContain("https://news.example/one");
    const refused = await call("read_page", { url: "http://169.254.169.254/" });
    expect(refused.isError).toBe(true);
    expect(refused.content[0].text).toContain("private or local");

    const member = (webSearch: boolean) => ({ id: `m${webSearch}`, name: webSearch ? "Scout" : "Quiet", emoji: "x", role: "r", mode: "fast", machine: "off", webSearch }) as never;
    const agents = memberAgents({ chat: { id: "c1" } as never, isGroup: true, primaryBot: member(true), members: [member(true), member(false)], botIds: [], storeNames: [] });
    expect(agents.scout.disallowedTools).toEqual(["WebSearch", "WebFetch"]);
    expect(agents.quiet.disallowedTools).toEqual(["WebSearch", "WebFetch", ...WEB_TOOL_NAMES]);
  });

  it("settings report whether search and the page reader answer", async () => {
    const r = await handle(req("GET", "/settings/websearch"), h.ctx);
    expect(await r.json()).toEqual({ search: true, reader: true, firewall: null });
    h.ctx.env.CRAWL4AI_URL = "http://127.0.0.1:1";
    expect(await (await handle(req("GET", "/settings/websearch"), h.ctx)).json()).toMatchObject({ search: true, reader: false });
  });
});
