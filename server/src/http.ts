export function json(data: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff", ...headers },
  });
}

export class HttpError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function bad(message: string): never {
  throw new HttpError(400, message);
}

export function notFound(message = "not found"): never {
  throw new HttpError(404, message);
}

/** Constant-time comparison so the token can't be guessed byte by byte. */
export function safeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const x = enc.encode(a);
  const y = enc.encode(b);
  let diff = x.length ^ y.length;
  const n = Math.max(x.length, y.length);
  for (let i = 0; i < n; i++) diff |= (x[i] ?? 0) ^ (y[i] ?? 0);
  return diff === 0;
}

export function isAuthorized(req: Request, token: string): boolean {
  if (!token || token.length < 24) return false; // refuse to run with a weak or missing token
  const header = req.headers.get("authorization") ?? "";
  const m = /^Bearer\s+(.+)$/i.exec(header);
  return !!m && safeEqual(m[1].trim(), token);
}

/** Read a JSON body, refusing anything over maxBytes (counted as it streams, not trusted from content-length). */
export async function readJson<T>(req: Request, maxBytes = 1_000_000): Promise<T> {
  const declared = Number(req.headers.get("content-length") ?? 0);
  if (declared > maxBytes) throw new HttpError(413, `request body too large (max ${Math.round(maxBytes / 1_000_000)} MB)`);
  if (!req.body) bad("invalid JSON body");
  const chunks: Uint8Array[] = [];
  let size = 0;
  const reader = req.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > maxBytes) {
      await reader.cancel().catch(() => undefined);
      throw new HttpError(413, `request body too large (max ${Math.round(maxBytes / 1_000_000)} MB)`);
    }
    chunks.push(value);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8")) as T;
  } catch {
    bad("invalid JSON body");
  }
}

export interface SseSend {
  (data: unknown, opts?: { id?: string; event?: string }): void;
}

/**
 * A Server-Sent Events response. `start` gets a send function and returns a cleanup; the stream closes when
 * the client goes away (signal) or `close` is called. A client that stops reading is dropped (with a
 * "resync" event if there is room), so a slow reader never holds memory or blocks the sender.
 */
export function sseResponse(signal: AbortSignal, start: (send: SseSend, close: () => void) => (() => void) | void, opts: { pingMs?: number; maxBufferBytes?: number } = {}): Response {
  const enc = new TextEncoder();
  const maxBuffer = opts.maxBufferBytes ?? 2_000_000;
  let cleanup: (() => void) | void;
  let closed = false;
  let ping: NodeJS.Timeout | undefined;
  const body = new ReadableStream<Uint8Array>(
    {
      start(controller) {
        const close = () => {
          if (closed) return;
          closed = true;
          if (ping) clearInterval(ping);
          try {
            cleanup?.();
          } catch {
            // ignore
          }
          try {
            controller.close();
          } catch {
            // already closed
          }
        };
        const write = (text: string) => {
          if (closed) return;
          if ((controller.desiredSize ?? 0) < -maxBuffer) {
            try {
              controller.enqueue(enc.encode(`event: resync\ndata: {"type":"resync","reason":"slow"}\n\n`));
            } catch {
              // ignore
            }
            close();
            return;
          }
          controller.enqueue(enc.encode(text));
        };
        const send: SseSend = (data, o = {}) => write(`${o.id ? `id: ${o.id}\n` : ""}${o.event ? `event: ${o.event}\n` : ""}data: ${JSON.stringify(data)}\n\n`);
        write(": connected\n\n");
        ping = setInterval(() => write(": ping\n\n"), opts.pingMs ?? 15_000);
        if (signal.aborted) return close();
        signal.addEventListener("abort", close, { once: true });
        cleanup = start(send, close);
      },
      cancel() {
        closed = true;
        if (ping) clearInterval(ping);
        try {
          cleanup?.();
        } catch {
          // ignore
        }
      },
    },
    new ByteLengthQueuingStrategy({ highWaterMark: 256_000 }),
  );
  return new Response(body, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache, no-store", "x-accel-buffering": "no", "x-content-type-options": "nosniff" } });
}

export function slug(s: string): string {
  const out = s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  return out || "x";
}

export function nowIso(): string {
  return new Date().toISOString();
}
