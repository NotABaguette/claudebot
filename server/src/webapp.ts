import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { extname, join, relative, sep } from "node:path";
import type { Ctx } from "./context.ts";

/**
 * The web app (built by Vite into dist/web), served under /app/. Only files found in the build folder at
 * startup are served, by exact path: no path is ever joined from the request, so "../" can't escape.
 */

const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".webmanifest": "application/manifest+json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".webp": "image/webp",
  ".woff2": "font/woff2",
  ".wasm": "application/wasm",
  ".map": "application/json; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
};

interface File {
  path: string;
  type: string;
  etag: string;
  body: Buffer;
}

const manifests = new Map<string, Map<string, File>>();

export function webDir(ctx: Ctx): string {
  return ctx.env.WEB_DIR ?? new URL("../dist/web/", import.meta.url).pathname;
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, out);
    else out.push(full);
  }
  return out;
}

function manifest(dir: string): Map<string, File> {
  let m = manifests.get(dir);
  if (m) return m;
  m = new Map();
  if (existsSync(dir)) {
    for (const full of walk(dir)) {
      const type = TYPES[extname(full).toLowerCase()];
      if (!type) continue;
      const rel = relative(dir, full).split(sep).join("/");
      const body = readFileSync(full);
      m.set(`/app/${rel}`, { path: rel, type, etag: `"${createHash("sha256").update(body).digest("base64url").slice(0, 22)}"`, body });
    }
  }
  manifests.set(dir, m);
  return m;
}

/** Forget the cached build (tests write a new one). */
export function resetWebCache(): void {
  manifests.clear();
}

export function securityHeaders(ctx: Ctx, req: Request): Record<string, string> {
  const host = new URL(req.url).host;
  const wsHost = (() => {
    try {
      return ctx.env.PUBLIC_URL ? new URL(ctx.env.PUBLIC_URL).host : host;
    } catch {
      return host;
    }
  })();
  const frame = ctx.env.PREVIEW_HOST ? `https://${ctx.env.PREVIEW_HOST}` : "'none'";
  return {
    "content-security-policy": [
      "default-src 'self'",
      "script-src 'self'",
      "style-src 'self' 'unsafe-inline'", // the terminal and React style attributes; scripts stay strict
      "img-src 'self' data: blob:",
      "font-src 'self'",
      `connect-src 'self' wss://${wsHost}`,
      `frame-src ${frame}`,
      "worker-src 'self'",
      "manifest-src 'self'",
      "media-src 'self' blob:",
      "object-src 'none'",
      "base-uri 'none'",
      "form-action 'self'",
      "frame-ancestors 'none'",
    ].join("; "),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "permissions-policy": "camera=(), geolocation=(), payment=(), usb=(), microphone=(self)",
  };
}

/** GET/HEAD /app/... */
export function serveWeb(ctx: Ctx, req: Request, pathname: string): Response {
  const files = manifest(webDir(ctx));
  const sec = securityHeaders(ctx, req);
  let file = files.get(pathname);
  if (!file && (pathname === "/app" || pathname === "/app/" || !extname(pathname))) file = files.get("/app/index.html");
  if (!file) {
    if (!files.size) return new Response("The web app isn't built on this server yet. Run: npm run build", { status: 404, headers: { "content-type": "text/plain; charset=utf-8", ...sec } });
    return new Response("not found", { status: 404, headers: { "content-type": "text/plain; charset=utf-8", ...sec } });
  }
  const immutable = file.path.startsWith("assets/");
  const headers: Record<string, string> = {
    "content-type": file.type,
    etag: file.etag,
    "cache-control": immutable ? "public, max-age=31536000, immutable" : "no-cache",
    ...sec,
  };
  if (file.path === "sw.js") headers["service-worker-allowed"] = "/app/";
  if (req.headers.get("if-none-match") === file.etag) return new Response(null, { status: 304, headers });
  return new Response(req.method === "HEAD" ? null : new Uint8Array(file.body), { status: 200, headers });
}
