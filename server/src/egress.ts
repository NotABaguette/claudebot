import { execFile } from "node:child_process";
import { lookup } from "node:dns/promises";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { type IncomingMessage, type Server, type ServerResponse, createServer, request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import { type Socket, connect, isIP } from "node:net";
import { join } from "node:path";
import { TLSSocket } from "node:tls";
import { promisify } from "node:util";
import { audit } from "./audit.ts";
import { type Db, newId } from "./db.ts";
import type { Env } from "./env.ts";
import { bad, nowIso, safeEqual } from "./http.ts";
import { matchRule } from "./rules.ts";
import { hostMatches, markSecretUsed, normalizeHosts, secretFor, secretHosts, validHost } from "./secrets.ts";
import { vaultOf } from "./vault.ts";

const run = promisify(execFile);

/**
 * Egress: everything a team machine sends to the internet goes through this proxy (HTTP_PROXY/HTTPS_PROXY in the
 * container; in allowlist mode the firewall drops anything that tries to go around it, see firewall.ts).
 *  - hosts are checked against the team's internet policy and your host rules
 *  - private, loopback and cloud-metadata addresses are always refused
 *  - for a host with a stored secret, the proxy terminates TLS with a certificate from Forge's own CA (trusted
 *    inside the containers only), adds the credential header, and forwards over a fresh, verified TLS
 *    connection. Code on the machine never sees the secret.
 *  - every other HTTPS connection is a plain tunnel: the proxy sees only the host name
 */

// ---------- the team's internet policy ----------

export type EgressMode = "open" | "allowlist";

export const PRESETS: Record<string, { label: string; hosts: string[] }> = {
  packages: {
    label: "Package registries",
    hosts: [
      "registry.npmjs.org",
      "registry.yarnpkg.com",
      "repo.yarnpkg.com",
      "pypi.org",
      "files.pythonhosted.org",
      "crates.io",
      "index.crates.io",
      "static.crates.io",
      "proxy.golang.org",
      "sum.golang.org",
      "rubygems.org",
      "index.rubygems.org",
      "repo.maven.apache.org",
      "repo1.maven.org",
      "plugins.gradle.org",
      "services.gradle.org",
      "jsr.io",
      "deno.land",
      "nodejs.org",
      "deb.nodesource.com",
      "archive.ubuntu.com",
      "security.ubuntu.com",
      "ports.ubuntu.com",
    ],
  },
  github: {
    label: "GitHub",
    hosts: ["github.com", "api.github.com", "codeload.github.com", "uploads.github.com", "objects.githubusercontent.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com"],
  },
};

/** Always reachable: Claude Code talks to the model API directly when a run uses your Claude plan. */
const ALWAYS = ["api.anthropic.com"];

export interface EgressPolicy {
  chatId: string;
  mode: EgressMode;
  hosts: string[];
  presets: string[];
  /** No row yet: a team created after deny-by-default (allowlist). */
  isDefault: boolean;
}

export async function getPolicy(db: Db, chatId: string): Promise<EgressPolicy> {
  const r = await db.prepare("SELECT mode, hosts, presets FROM egress_policy WHERE chat_id = ?").bind(chatId).first<{ mode: EgressMode; hosts: string; presets: string }>();
  if (!r) return { chatId, mode: "allowlist", hosts: [], presets: ["packages", "github"], isDefault: true };
  return { chatId, mode: r.mode === "open" ? "open" : "allowlist", hosts: JSON.parse(r.hosts), presets: JSON.parse(r.presets), isDefault: false };
}

export async function setPolicy(db: Db, chatId: string, patch: { mode?: string; hosts?: unknown; presets?: unknown }): Promise<EgressPolicy> {
  const cur = await getPolicy(db, chatId);
  const mode = patch.mode === undefined ? cur.mode : patch.mode;
  if (mode !== "open" && mode !== "allowlist") bad("mode must be open or allowlist");
  const hosts = patch.hosts === undefined ? cur.hosts : normalizeHosts(patch.hosts).slice(0, 200);
  const presets = patch.presets === undefined ? cur.presets : (Array.isArray(patch.presets) ? patch.presets.map(String) : []).filter((p) => p in PRESETS);
  await db
    .prepare("INSERT INTO egress_policy (chat_id, mode, hosts, presets, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(chat_id) DO UPDATE SET mode = excluded.mode, hosts = excluded.hosts, presets = excluded.presets, updated_at = excluded.updated_at")
    .bind(chatId, mode, JSON.stringify(hosts), JSON.stringify(presets), nowIso())
    .run();
  return getPolicy(db, chatId);
}

/** Every host an allowlist team may reach: its own list, its presets, the hosts of its secrets, and the model API. */
export async function allowedHosts(env: Env, p: EgressPolicy): Promise<string[]> {
  return [...new Set([...p.hosts, ...p.presets.flatMap((k) => PRESETS[k]?.hosts ?? []), ...(await secretHosts(env, p.chatId)), ...ALWAYS])];
}

export type HostDecision = { allow: true } | { allow: false; reason: string };

export async function decideHost(env: Env, chatId: string, host: string, port: number): Promise<HostDecision> {
  const h = host.toLowerCase().replace(/\.$/, "");
  const rule = await matchRule(env.DB, "host", h);
  if (rule?.action === "block") return { allow: false, reason: `blocked by your rule "${rule.pattern}"` };
  const p = await getPolicy(env.DB, chatId);
  if (p.mode === "open") return port === 25 ? { allow: false, reason: "mail (port 25) is not allowed" } : { allow: true };
  if (port !== 443 && port !== 80) return { allow: false, reason: `this team's internet is limited to an allowlist (web ports only); port ${port} is closed` };
  const list = await allowedHosts(env, p);
  if (list.some((pattern) => hostMatches(pattern, h))) return { allow: true };
  return { allow: false, reason: `this team's internet is limited to an allowlist and ${h} isn't on it. Ask the user to allow it (chat → Machine → Internet).` };
}

// ---------- addresses ----------

export { privateAddress } from "./addresses.ts";
import { privateAddress } from "./addresses.ts";

// ---------- the CA for hosts that carry a secret ----------

export class EgressCA {
  readonly dir: string;
  readonly certFile: string;
  private keyFile: string;
  private leaves = new Map<string, Promise<{ key: string; cert: string }>>();
  constructor(dir: string) {
    this.dir = dir;
    this.certFile = join(dir, "ca.crt");
    this.keyFile = join(dir, "ca.key");
  }

  async ensure(): Promise<void> {
    if (existsSync(this.certFile) && existsSync(this.keyFile)) return;
    mkdirSync(join(this.dir, "leaf"), { recursive: true, mode: 0o700 });
    await run("openssl", [
      "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", this.keyFile, "-out", this.certFile,
      "-days", "3650", "-subj", "/CN=Forge egress CA (team machines only)",
      "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
    ]);
  }

  /** A certificate for one host, minted on first use and kept for 300 days. */
  leaf(host: string): Promise<{ key: string; cert: string }> {
    if (!validHost(host) || host.startsWith("*.")) return Promise.reject(new Error(`bad host ${host}`));
    let p = this.leaves.get(host);
    if (!p) {
      p = this.mint(host);
      this.leaves.set(host, p);
      p.catch(() => this.leaves.delete(host));
    }
    return p;
  }

  private async mint(host: string): Promise<{ key: string; cert: string }> {
    await this.ensure();
    const base = join(this.dir, "leaf", host);
    const fresh = existsSync(`${base}.crt`) && Date.now() - statSync(`${base}.crt`).mtimeMs < 300 * 86400_000;
    if (!fresh) {
      const ext = `${base}.ext`;
      writeFileSync(ext, `subjectAltName=DNS:${host}\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n`);
      await run("openssl", ["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", `${base}.key`, "-out", `${base}.csr`, "-subj", `/CN=${host}`]);
      await run("openssl", ["x509", "-req", "-in", `${base}.csr`, "-CA", this.certFile, "-CAkey", this.keyFile, "-set_serial", `0x${newId("").replace(/[^0-9a-f]/g, "").slice(0, 16) || "1"}`, "-days", "397", "-extfile", ext, "-out", `${base}.crt`]);
    }
    return { key: readFileSync(`${base}.key`, "utf8"), cert: readFileSync(`${base}.crt`, "utf8") };
  }
}

// ---------- credentials a team machine uses to reach the proxy ----------

/** user:password for the proxy URL. Deterministic (keyed hash of the chat), so it survives restarts. */
export function proxyCredentials(env: Env, chatId: string): { user: string; pass: string } {
  return { user: Buffer.from(chatId).toString("base64url"), pass: vaultOf(env).mac(`egress:${chatId}`) };
}

function chatOfAuth(env: Env, header: string | undefined): string | null {
  const m = /^Basic\s+(.+)$/i.exec(header ?? "");
  if (!m) return null;
  const raw = Buffer.from(m[1], "base64").toString();
  const i = raw.indexOf(":");
  if (i < 0) return null;
  const chatId = Buffer.from(raw.slice(0, i), "base64url").toString();
  if (!chatId) return null;
  return safeEqual(raw.slice(i + 1), proxyCredentials(env, chatId).pass) ? chatId : null;
}

// ---------- the proxy ----------

export interface EgressOptions {
  /** Trust for upstream TLS (tests: a fake upstream's CA). Default: the system's. */
  upstreamCa?: string;
  /** Tests run upstreams on 127.0.0.1. */
  allowPrivate?: boolean;
}

interface Denied {
  host: string;
  reason: string;
  at: string;
  count: number;
}

interface Target {
  chatId: string;
  host: string;
  port: number;
  addr: string;
}

export class EgressProxy {
  readonly server: Server;
  readonly ca: EgressCA;
  private mitm: Server;
  private env: Env;
  private opts: EgressOptions;
  private denied = new Map<string, Denied[]>();
  private lastSecretLog = new Map<string, number>();
  private targets = new WeakMap<object, Target>();

  constructor(env: Env, opts: EgressOptions = {}) {
    this.env = env;
    this.opts = opts;
    this.ca = new EgressCA(join(env.DATA_DIR, "egress"));
    this.mitm = createServer((req, res) => void this.forwardWithSecret(req, res));
    this.server = createServer((req, res) => void this.plainHttp(req, res));
    this.server.on("connect", (req, socket, head) => void this.onConnect(req, socket as Socket, head));
  }

  /** Hosts this chat's machine tried and was refused, newest first (for "Allow" buttons). */
  recentDenied(chatId: string): Denied[] {
    return [...(this.denied.get(chatId) ?? [])].sort((a, b) => b.at.localeCompare(a.at));
  }

  private noteDenied(chatId: string, host: string, reason: string): void {
    const list = this.denied.get(chatId) ?? [];
    const hit = list.find((d) => d.host === host);
    if (hit) {
      hit.count++;
      hit.at = nowIso();
    } else {
      list.push({ host, reason, at: nowIso(), count: 1 });
      if (list.length > 30) list.sort((a, b) => b.at.localeCompare(a.at)).splice(30);
      void audit(this.env.DB, { actor: `machine:${chatId}`, action: "egress.denied", target: host, detail: reason });
    }
    this.denied.set(chatId, list);
  }

  private async resolve(host: string): Promise<string> {
    const addrs = isIP(host) ? [host] : (await lookup(host, { all: true })).map((a) => a.address);
    if (!addrs.length) throw new Error(`can't resolve ${host}`);
    if (!this.opts.allowPrivate && addrs.some(privateAddress)) throw new Error(`${host} is a private or local address`);
    return addrs.find((a) => isIP(a) === 4) ?? addrs[0];
  }

  private async check(chatId: string, host: string, port: number): Promise<{ ok: true; addr: string } | { ok: false; status: number; reason: string }> {
    const d = await decideHost(this.env, chatId, host, port);
    if (!d.allow) {
      this.noteDenied(chatId, host, d.reason);
      return { ok: false, status: 403, reason: d.reason };
    }
    try {
      return { ok: true, addr: await this.resolve(host) };
    } catch (e) {
      const reason = (e as Error).message;
      if (/private|local/.test(reason)) this.noteDenied(chatId, host, reason);
      return { ok: false, status: /private|local/.test(reason) ? 403 : 502, reason };
    }
  }

  private async onConnect(req: IncomingMessage, socket: Socket, head: Buffer): Promise<void> {
    socket.on("error", () => socket.destroy());
    const refuse = (status: number, reason: string) => {
      socket.end(`HTTP/1.1 ${status} ${status === 407 ? "Proxy Authentication Required" : status === 403 ? "Forbidden" : "Bad Gateway"}\r\ncontent-type: text/plain\r\nx-forge-reason: ${reason.replace(/[\r\n]/g, " ").slice(0, 300)}\r\n${status === 407 ? 'proxy-authenticate: Basic realm="forge"\r\n' : ""}connection: close\r\n\r\nForge: ${reason}\n`);
    };
    const chatId = chatOfAuth(this.env, req.headers["proxy-authorization"]);
    if (!chatId) return refuse(407, "proxy credentials missing or wrong");
    const m = /^\[?([^\]]+?)\]?:(\d{1,5})$/.exec(req.url ?? "");
    if (!m) return refuse(403, "bad CONNECT target");
    const host = m[1].toLowerCase();
    const port = Number(m[2]);
    const c = await this.check(chatId, host, port);
    if (!c.ok) return refuse(c.status, c.reason);
    const secret = port === 443 && !isIP(host) ? await secretFor(this.env, chatId, host).catch(() => null) : null;
    if (secret) {
      // terminate TLS here, add the credential, forward over a verified connection (forwardWithSecret)
      let leaf: { key: string; cert: string };
      try {
        leaf = await this.ca.leaf(host);
      } catch (e) {
        return refuse(502, `couldn't prepare TLS for ${host}: ${(e as Error).message}`);
      }
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      if (head.length) socket.unshift(head);
      const tls = new TLSSocket(socket, { isServer: true, key: leaf.key, cert: leaf.cert, ALPNProtocols: ["http/1.1"] });
      tls.on("error", () => tls.destroy());
      this.targets.set(tls, { chatId, host, port, addr: c.addr });
      this.mitm.emit("connection", tls);
      return;
    }
    const up = connect(port, c.addr);
    up.setTimeout(30_000, () => up.destroy());
    up.on("connect", () => {
      up.setTimeout(0);
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      if (head.length) up.write(head);
      socket.pipe(up);
      up.pipe(socket);
    });
    up.on("error", () => (socket.writable ? refuse(502, `couldn't connect to ${host}:${port}`) : socket.destroy()));
    socket.on("close", () => up.destroy());
  }

  private async forwardWithSecret(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const t = this.targets.get(req.socket);
    if (!t) {
      res.writeHead(500).end();
      return;
    }
    const secret = await secretFor(this.env, t.chatId, t.host).catch(() => null);
    const headers: Record<string, string | string[]> = {};
    for (const [k, v] of Object.entries(req.headers)) if (v !== undefined && !k.startsWith("proxy-")) headers[k] = v;
    headers.host = t.port === 443 ? t.host : `${t.host}:${t.port}`;
    if (secret) {
      headers[secret.header] = secret.value;
      const key = `${t.chatId}|${secret.id}`;
      if (Date.now() - (this.lastSecretLog.get(key) ?? 0) > 10 * 60_000) {
        this.lastSecretLog.set(key, Date.now());
        void audit(this.env.DB, { actor: `machine:${t.chatId}`, action: "secret.used", target: t.host, detail: { secret: secret.name } });
        void markSecretUsed(this.env, secret.id);
      }
    }
    const up = httpsRequest({ host: t.addr, servername: t.host, port: t.port, method: req.method, path: req.url, headers, ca: this.opts.upstreamCa, timeout: 120_000 }, (r) => {
      res.writeHead(r.statusCode ?? 502, r.statusMessage, r.rawHeaders);
      r.pipe(res);
    });
    up.on("timeout", () => up.destroy(new Error("upstream timed out")));
    up.on("error", (e) => {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" }).end(`Forge: ${t.host}: ${e.message}\n`);
      else res.destroy();
    });
    req.pipe(up);
  }

  /** Plain http:// requests (apt, some package mirrors). Never carries a secret. */
  private async plainHttp(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const chatId = chatOfAuth(this.env, req.headers["proxy-authorization"]);
    if (!chatId) {
      res.writeHead(407, { "proxy-authenticate": 'Basic realm="forge"', "content-type": "text/plain" }).end("Forge: proxy credentials missing or wrong\n");
      return;
    }
    let url: URL;
    try {
      url = new URL(req.url ?? "");
      if (url.protocol !== "http:") throw new Error();
    } catch {
      res.writeHead(400, { "content-type": "text/plain" }).end("Forge: send absolute http:// URLs, or CONNECT for https\n");
      return;
    }
    const port = Number(url.port || 80);
    const c = await this.check(chatId, url.hostname.replace(/^\[|\]$/g, ""), port);
    if (!c.ok) {
      res.writeHead(c.status, { "content-type": "text/plain", "x-forge-reason": c.reason.slice(0, 300) }).end(`Forge: ${c.reason}\n`);
      return;
    }
    const headers: Record<string, string | string[]> = {};
    for (const [k, v] of Object.entries(req.headers)) if (v !== undefined && !k.startsWith("proxy-")) headers[k] = v;
    headers.host = url.host;
    const up = httpRequest({ host: c.addr, port, method: req.method, path: url.pathname + url.search, headers, timeout: 120_000 }, (r) => {
      res.writeHead(r.statusCode ?? 502, r.statusMessage, r.rawHeaders);
      r.pipe(res);
    });
    up.on("timeout", () => up.destroy(new Error("upstream timed out")));
    up.on("error", (e) => {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" }).end(`Forge: ${e.message}\n`);
      else res.destroy();
    });
    req.pipe(up);
  }

  async listen(port: number, host: string): Promise<number> {
    await this.ca.ensure();
    await new Promise<void>((r) => this.server.listen(port, host, r));
    const a = this.server.address();
    return typeof a === "object" && a ? a.port : port;
  }

  close(): Promise<void> {
    return new Promise((r) => {
      this.server.close(() => r());
      this.server.closeAllConnections();
    });
  }
}
