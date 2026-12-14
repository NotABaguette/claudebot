#!/usr/bin/env node
import { recoverTasks } from "./taskboard.ts";
import Anthropic from "@anthropic-ai/sdk";
import { resumeInTelegram, startTelegram } from "./telegram.ts";
import { drain, resumeInterrupted } from "./lanehub.ts";
import { chmodSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { type IncomingMessage, type ServerResponse, createServer } from "node:http";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { WebSocketServer, type WebSocket } from "ws";
import { attachLiveSheet, nextcloudUser, sameOrigin } from "./livesheet.ts";
import { Approvals } from "./approvals.ts";
import { review } from "./reviewer.ts";
import { Brain, rebuildSkillIndex } from "./brain.ts";
import { seedSkills } from "./improve.ts";
import { type Ctx, newBus } from "./context.ts";
import { openDb } from "./db.ts";
import { loadModelSettings } from "./modelsettings.ts";
import { envFromProcess, loadEnvFile } from "./env.ts";
import { handle } from "./index.ts";
import { authorizeUpgrade } from "./websession.ts";
import { DockerRuntime, LocalRuntime, type Runtime, stageAgentBinary } from "./machine.ts";
import { Meter, meteredFetch } from "./meter.ts";
import { dispatch, installRuntime, requeueInterrupted } from "./queue.ts";
import { startScheduler } from "./routines.ts";
import { RunTokens, forwardModelCall } from "./runproxy.ts";
import { proxyMcp } from "./mcphub.ts";
import { teamBox } from "./team.ts";
import { listRolePrompts } from "./roleprompts.ts";
import { loadCustomModels } from "./custommodels.ts";
import { startFileIndexer } from "./fileindex.ts";
import { importOfficeSeed } from "./seed.ts";
import { coeditOnly } from "./coedit.ts";

// ---------- Node http <-> fetch Request/Response ----------

/** The request's URL, or null when the request line or Host header cannot make one ("Host: a b"). */
export function requestUrl(rawUrl: string | undefined, base: string): URL | null {
  try {
    return new URL(rawUrl ?? "/", base);
  } catch {
    return null;
  }
}

/** Thrown by toRequest for a request no URL can be built from; answered 400. */
export class MalformedRequest extends Error {}

export function toRequest(req: IncomingMessage, res: ServerResponse, base: string): Request {
  const url = requestUrl(req.url, base);
  if (!url) throw new MalformedRequest("malformed request URL or Host header");
  const ac = new AbortController();
  res.on("close", () => ac.abort());
  const headers = new Headers();
  for (let i = 0; i < req.rawHeaders.length; i += 2) headers.append(req.rawHeaders[i], req.rawHeaders[i + 1]);
  headers.set("x-forge-remote", req.socket.remoteAddress ?? ""); // never taken from the client
  const method = req.method ?? "GET";
  const body = method === "GET" || method === "HEAD" ? undefined : (Readable.toWeb(req) as ReadableStream<Uint8Array>);
  return new Request(url, { method, headers, body, signal: ac.signal, duplex: "half" } as RequestInit);
}

/**
 * A Node request listener that never lets one request take the process down: a malformed request (a Host
 * header no URL can be built from) is answered 400, and anything the handler throws 500, instead of an
 * unhandled rejection that ends the server.
 */
export function safeListener(fn: (req: IncomingMessage, res: ServerResponse) => Promise<void>): (req: IncomingMessage, res: ServerResponse) => void {
  return (req, res) => {
    fn(req, res).catch((e: unknown) => {
      const malformed = e instanceof MalformedRequest;
      if (!malformed) console.error("request failed:", (e as Error)?.message ?? e);
      if (res.headersSent) {
        res.destroy();
        return;
      }
      res.writeHead(malformed ? 400 : 500, { "content-type": "application/json", connection: "close" });
      res.end(JSON.stringify({ error: malformed ? "bad request" : "internal error" }));
    });
  };
}

export async function sendResponse(res: ServerResponse, response: Response): Promise<void> {
  const headers: Record<string, string | string[]> = {};
  response.headers.forEach((v, k) => {
    if (k !== "set-cookie") headers[k] = v;
  });
  // Headers iteration yields one entry per Set-Cookie line; keep them all, not just the last.
  const cookies = response.headers.getSetCookie();
  if (cookies.length) headers["set-cookie"] = cookies;
  res.writeHead(response.status, headers);
  if (!response.body) return void res.end();
  if (response.headers.get("content-type")?.includes("text/event-stream")) res.flushHeaders();
  try {
    for await (const chunk of response.body as unknown as AsyncIterable<Uint8Array>) {
      if (res.destroyed) break;
      if (!res.write(chunk)) await new Promise((r) => res.once("drain", r));
    }
  } catch {
    // client went away mid-stream
  } finally {
    res.end();
  }
}

// ---------- the agent binary (Claude Code, shipped with the Agent SDK) ----------

export function findAgentBinary(): string {
  if (process.env.FORGE_AGENT_BIN) return process.env.FORGE_AGENT_BIN;
  const require = createRequire(import.meta.url);
  const plat = `${process.platform}-${process.arch}`;
  for (const name of [`@anthropic-ai/claude-agent-sdk-${plat}`, `@anthropic-ai/claude-agent-sdk-${plat}-musl`]) {
    try {
      return join(dirname(require.resolve(`${name}/package.json`)), "claude");
    } catch {
      // try the next one
    }
  }
  throw new Error("Claude Code binary not found: run `npm install` in the server folder, or set FORGE_AGENT_BIN");
}

// ---------- terminal: WebSocket <-> pty running tmux in the team machine ----------

async function attachTerminal(ctx: Ctx, ws: WebSocket, chatId: string, cols: number, rows: number): Promise<void> {
  let pty: typeof import("node-pty");
  try {
    pty = await import("node-pty");
  } catch {
    ws.send(JSON.stringify({ type: "error", message: "terminal support (node-pty) is not installed on the server" }));
    return ws.close();
  }
  const { box } = await teamBox(ctx, chatId);
  const cmd = ctx.runtime.ptyCommand(box);
  const term = pty.spawn(cmd.file, cmd.args, { name: "xterm-256color", cols, rows, cwd: cmd.cwd, env: cmd.env });
  term.onData((d) => ws.readyState === ws.OPEN && ws.send(Buffer.from(d, "utf8"), { binary: true }));
  term.onExit(() => ws.readyState === ws.OPEN && ws.close(1000, "shell exited"));
  ws.on("message", (data, isBinary) => {
    if (isBinary) return term.write((data as Buffer).toString("utf8"));
    const text = data.toString();
    try {
      const msg = JSON.parse(text) as { type?: string; cols?: number; rows?: number; data?: string };
      if (msg.type === "resize" && msg.cols && msg.rows) return term.resize(Math.min(500, msg.cols), Math.min(200, msg.rows));
      if (msg.type === "input" && typeof msg.data === "string") return term.write(msg.data);
    } catch {
      term.write(text); // plain text frames are keystrokes too
    }
  });
  // closing the socket detaches; tmux keeps the session (and anything running in it) alive
  ws.on("close", () => term.kill());
  const keepAlive = setInterval(() => ws.readyState === ws.OPEN && ws.ping(), 20_000);
  ws.on("close", () => clearInterval(keepAlive));
}

// ---------- boot ----------

export interface Started {
  ctx: Ctx;
  url: string;
  internalUrl: string;
  close: () => Promise<void>;
}

export async function start(opts: { port?: number; host?: string; runtime?: Runtime; drainMs?: number } = {}): Promise<Started> {
  loadEnvFile(process.env.FORGE_ENV_FILE ?? "/etc/forge/forge.env");
  const dataDir = process.env.FORGE_DATA_DIR ?? "/srv/forge";
  mkdirSync(dataDir, { recursive: true });
  const db = openDb(join(dataDir, "forge.db"));
  const env = envFromProcess(db);
  if (env.APP_TOKEN.length < 24) throw new Error("APP_TOKEN missing or shorter than 24 characters (see /etc/forge/forge.env)");
  if (!env.ANTHROPIC_API_KEY) console.warn("No model API key yet (MODEL_API_KEY): bots can't answer until you add one in the app (Settings → Model provider)");

  const agentBin = (() => {
    try {
      return findAgentBinary();
    } catch (e) {
      console.warn(String((e as Error).message));
      return "claude";
    }
  })();
  let runtime: Runtime;
  let internalHost = "127.0.0.1";
  if (opts.runtime) runtime = opts.runtime;
  else if (env.RUNTIME === "local") runtime = new LocalRuntime(dataDir);
  else {
    let agentBinDir = process.env.FORGE_AGENT_BIN_DIR ?? dirname(agentBin);
    if (!process.env.FORGE_AGENT_BIN_DIR) {
      try {
        agentBinDir = stageAgentBinary(agentBin, join(dataDir, "agent-bin"));
      } catch (e) {
        console.warn(`could not copy the agent binary to ${join(dataDir, "agent-bin")} (${(e as Error).message}): team machines started before an update will need a restart`);
      }
    }
    if (process.platform !== "linux" && !process.env.FORGE_AGENT_BIN_DIR) console.warn("Docker runtime on a non-Linux host: set FORGE_AGENT_BIN_DIR to a folder with the Linux `claude` binary (install.sh does this)");
    const docker = new DockerRuntime({ dataDir, image: env.WORKSPACE_IMAGE, agentBinDir, memory: process.env.FORGE_TEAM_MEMORY, cpus: process.env.FORGE_TEAM_CPUS });
    runtime = docker;
    try {
      internalHost = await docker.ensureNetwork(); // team machines reach the model proxy on their network's gateway
    } catch (e) {
      console.warn("Docker is not available yet:", String((e as Error).message).slice(0, 200));
    }
  }

  const bus = newBus();
  const pending = new Set<Promise<unknown>>();
  const internalPort = Number(process.env.FORGE_INTERNAL_PORT ?? (opts.port === 0 ? 0 : 8788));
  const meter = new Meter(db, bus, env);
  const ctx: Ctx = {
    env,
    db,
    // every call goes through the gateway, which reads the live provider settings (Anthropic or OpenAI-compatible)
    client: new Anthropic({ apiKey: "via-gateway", baseURL: "http://model-gateway.invalid", fetch: meteredFetch(() => env, meter), maxRetries: 2 }),
    brain: new Brain(join(dataDir, "brain"), db),
    runtime,
    approvals: new Approvals(db, env, bus),
    bus,
    runTokens: new RunTokens(),
    meter,
    agentBin,
    internalUrl: "",
    defer: (p) => {
      const tracked = p.catch((e) => console.error("background task failed", e)).finally(() => pending.delete(tracked));
      pending.add(tracked);
    },
  };
  await ctx.approvals.expireStale();
  // the owner's model settings (Settings → Models): the tier map and the proxy's allowlist follow them from here
  await loadModelSettings(db).catch((e) => console.warn("model settings not loaded; using the defaults", e));
  // with Auto review on, a flagged action is looked at by the reviewer before you are asked (reviewer.ts)
  ctx.approvals.reviewer = (req) => review(ctx, req);
  // also moves skills from before they were folders; a failure here must not keep the server from starting
  await rebuildSkillIndex(ctx.brain).catch((e) => console.warn("skills index not rebuilt", e));
  const seeded = await seedSkills(ctx.brain).catch((e) => (console.warn("starter skills not installed", e), [] as string[]));
  if (seeded.length) console.log(`starter skills installed: ${seeded.join(", ")}`);
  const interrupted = await requeueInterrupted(ctx);
  if (interrupted.requeued) console.log(`${interrupted.requeued} run(s) interrupted by a restart will resume`);
  if (interrupted.failed) console.log(`${interrupted.failed} run(s) were interrupted too many times and failed`);
  installRuntime(ctx);
  listRolePrompts(ctx.env); // role prompts: the edited copies in DATA_DIR win (roleprompts.ts)
  await loadCustomModels(ctx); // custom models and each team's assignments (custommodels.ts)
  // the installer's one-shot hand-over: editor JWT secret, Office account and connection, into the vault (seed.ts)
  await importOfficeSeed(ctx).then((r) => r.found && console.log(`installer seed imported: editor ${r.editor}, nextcloud ${r.nextcloud}, connection ${r.connection}`)).catch((e) => console.warn("installer seed not imported", e));

  // internal listener, per-run tokens only: the model proxy, and connected MCP servers (mcphub.ts)
  const internal = createServer(safeListener(async (req, res) => {
    const request = toRequest(req, res, "http://internal");
    const mcp = /^\/mcp\/(conn_[0-9a-f]+)$/.exec(new URL(request.url).pathname);
    const out = mcp ? proxyMcp(ctx, request, mcp[1]) : forwardModelCall(env, ctx.runTokens, request, meter);
    await sendResponse(res, await out.catch(() => Response.json({ error: "upstream failed" }, { status: 502 })));
  }));
  await new Promise<void>((r) => internal.listen(internalPort, internalHost, r));
  const ia = internal.address();
  ctx.internalUrl = `http://${internalHost}:${typeof ia === "object" && ia ? ia.port : internalPort}`;

  // public listener: the app's API (put Caddy or Tailscale in front for HTTPS)
  const host = opts.host ?? process.env.FORGE_HOST ?? "127.0.0.1";
  const port = opts.port ?? Number(process.env.FORGE_PORT ?? 8787);
  const server = createServer(safeListener(async (req, res) => {
    const request = toRequest(req, res, `http://${req.headers.host ?? "localhost"}`);
    await sendResponse(res, await handle(request, ctx));
  }));
  server.requestTimeout = 0; // SSE and long commands
  server.headersTimeout = 60_000;
  const wss = new WebSocketServer({ noServer: true, maxPayload: 1_000_000 });
  server.on("upgrade", async (req, socket, head) => {
    const url = requestUrl(req.url, "http://x");
    if (!url) {
      socket.destroy();
      return;
    }
    // the live sheet panel in ONLYOFFICE: a Nextcloud user, never the operator (livesheet.ts)
    if (url.pathname === "/livesheet/ws") {
      const user = sameOrigin(req.headers.origin, req.headers.host) ? await nextcloudUser(ctx, req.headers.cookie) : null;
      if (!user) {
        socket.write("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n");
        return socket.destroy();
      }
      return wss.handleUpgrade(req, socket, head, (ws) => {
        attachLiveSheet(ctx, ws, user, { key: url.searchParams.get("doc"), title: url.searchParams.get("title") }).catch((e) => {
          ws.send(JSON.stringify({ type: "error", message: String((e as Error).message ?? e) }));
          ws.close();
        });
      });
    }
    const m = /^\/chats\/([^/]+)\/machine\/terminal$/.exec(url.pathname);
    const fake = new Request(`http://${req.headers.host ?? "localhost"}${req.url ?? "/"}`, {
      headers: { authorization: String(req.headers.authorization ?? ""), cookie: String(req.headers.cookie ?? ""), origin: String(req.headers.origin ?? ""), "x-forwarded-proto": String(req.headers["x-forwarded-proto"] ?? "") },
    });
    const onPreviewHost = !!env.PREVIEW_HOST && (req.headers.host ?? "").split(":")[0].toLowerCase() === env.PREVIEW_HOST.toLowerCase();
    if (!m || onPreviewHost || !(await authorizeUpgrade(ctx, fake))) {
      socket.write("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n");
      return socket.destroy();
    }
    wss.handleUpgrade(req, socket, head, (ws) => {
      const cols = Math.max(20, Math.min(500, Number(url.searchParams.get("cols") ?? 80) || 80));
      const rows = Math.max(5, Math.min(200, Number(url.searchParams.get("rows") ?? 24) || 24));
      attachTerminal(ctx, ws, decodeURIComponent(m[1]), cols, rows).catch((e) => {
        ws.send(JSON.stringify({ type: "error", message: String((e as Error).message ?? e) }));
        ws.close();
      });
    });
  });
  await new Promise<void>((r) => server.listen(port, host, r));
  // ONLYOFFICE's way in (coedit.ts): a unix socket that answers only the editor's file and callback routes. The
  // co-editing relay on ONLYOFFICE's network forwards to it (office/deploy compose.yaml, coedit-relay).
  const coeditSocket = process.env.FORGE_COEDIT_SOCKET;
  let coeditServer: ReturnType<typeof createServer> | null = null;
  if (coeditSocket) {
    rmSync(coeditSocket, { force: true });
    coeditServer = createServer(safeListener(async (req, res) => {
      const request = toRequest(req, res, "http://coedit");
      if (!coeditOnly(new URL(request.url).pathname, request.method)) return void (await sendResponse(res, new Response("not found", { status: 404 })));
      await sendResponse(res, await handle(request, ctx));
    }));
    await new Promise<void>((r) => coeditServer!.listen(coeditSocket, r));
    chmodSync(coeditSocket, 0o666);
  }
  const a = server.address();
  const url = `http://${host}:${typeof a === "object" && a ? a.port : port}`;
  const stopScheduler = startScheduler(ctx);
  const stopIndexer = startFileIndexer(ctx); // the Nextcloud file index (fileindex.ts); a no-op without FORGE_DESK_URL
  // tasks whose worker the restart lost go back to the queue with a note, to be resumed from their body
  await recoverTasks(ctx).then((n) => n && console.log(`task board: ${n} task(s) back in the queue after the restart`)).catch((e) => console.warn("task board recovery failed", e));
  void dispatch(ctx); // resume what the restart interrupted, start what was queued
  console.log(`Forge server on ${url} (runtime: ${runtime.kind}, data: ${dataDir})`);
  const stopTelegram = await startTelegram(ctx); // a no-op without TELEGRAM_BOT_TOKEN
  // replies the restart interrupted are answered now
  const resumed = await resumeInterrupted(ctx, { render: (chatId, user, fromSeq) => resumeInTelegram(ctx, chatId, user, fromSeq) }).catch((e) => (console.warn("interrupted replies not resumed", e), [] as string[]));
  if (resumed.length) console.log(`${resumed.length} chat repl${resumed.length === 1 ? "y" : "ies"} interrupted by a restart: answering now`);
  return {
    ctx,
    url,
    internalUrl: ctx.internalUrl,
    close: async () => {
      // let replies in progress finish first (a restart then costs nobody an answer); what is still running after
      // a minute is answered again when the server is back
      const left = await drain(ctx, opts.drainMs ?? 60_000);
      if (left) console.log(`${left} chat repl${left === 1 ? "y" : "ies"} still in progress: resumed after the restart`);
      stopScheduler();
      stopIndexer();
      stopTelegram();
      wss.clients.forEach((c) => c.terminate());
      await new Promise((r) => server.close(r));
      server.closeAllConnections();
      await new Promise((r) => internal.close(r));
      if (coeditServer) await new Promise((r) => coeditServer!.close(r));
    },
  };
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].split("/").pop() ?? "\0")) {
  if (!existsSync(process.env.FORGE_ENV_FILE ?? "/etc/forge/forge.env") && !process.env.APP_TOKEN) {
    console.error("No config found. Run install.sh, or set APP_TOKEN and ANTHROPIC_API_KEY.");
  }
  start().then(
    (s) => {
      const stop = () => s.close().finally(() => process.exit(0));
      process.on("SIGTERM", stop);
      process.on("SIGINT", stop);
    },
    (e) => {
      console.error(String((e as Error).message ?? e));
      process.exit(1);
    },
  );
}
