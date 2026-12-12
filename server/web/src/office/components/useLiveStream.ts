// A desk's live event stream (GET /desks/{desk_id}/events/stream): server-sent events whose `id` is the event's
// seq and whose `data` is one Event as JSON. Every reconnect resumes after the last seq seen by sending it as
// Last-Event-ID, as the contract asks, so no event is lost across a dropped connection, a server restart or a
// remount; reconnects back off exponentially with jitter (1 s doubling to 30 s, or the server's `retry:`).
//
// This reads the stream with fetch rather than the browser's EventSource: an EventSource sends Last-Event-ID only
// on its own internal retries, never on a new connection, and gives up for good on an HTTP error, so the cursor
// would be lost exactly when it matters. The wire format is the same text/event-stream.
import { useEffect, useRef, useState } from "react";
import { OFFICE_UNAUTHORIZED, officeUrl, opPath } from "../api.ts";
import type { Event as DeskEvent } from "../contract.gen.ts";

export type LiveState = "connecting" | "open" | "retrying" | "stopped";

export interface LiveStreamHandlers {
  onEvent: (e: DeskEvent) => void;
  onState?: (s: LiveState, info?: { attempt: number; delayMs?: number; status?: number }) => void;
  /** Called with each new cursor (the last event id seen). */
  onCursor?: (id: string) => void;
}

export interface LiveStreamOptions {
  /** Resume after this event id. */
  cursor?: string | null;
  baseMs?: number;
  maxMs?: number;
  /** For tests. */
  fetchImpl?: typeof fetch;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  random?: () => number;
}

const defaultSleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(t), resolve()), { once: true });
  });

/** The delay before reconnect attempt `attempt` (0-based): base * 2^attempt capped at max, with 50-100% jitter. */
export function backoffDelay(attempt: number, baseMs: number, maxMs: number, random: () => number = Math.random): number {
  const ceiling = Math.min(maxMs, baseMs * 2 ** Math.min(attempt, 20));
  return Math.round(ceiling * (0.5 + random() / 2));
}

/** Split a text/event-stream into events. Feed it chunks; it calls `emit` for each complete event. */
export function sseParser(emit: (ev: { id?: string; event?: string; data: string; retry?: number }) => void) {
  let buf = "";
  let data: string[] = [];
  let id: string | undefined;
  let event: string | undefined;
  let retry: number | undefined;
  const line = (l: string) => {
    if (l === "") {
      if (data.length || id !== undefined) emit({ id, event, data: data.join("\n"), retry });
      data = [];
      id = undefined;
      event = undefined;
      retry = undefined;
      return;
    }
    if (l.startsWith(":")) return;
    const c = l.indexOf(":");
    const field = c < 0 ? l : l.slice(0, c);
    const value = c < 0 ? "" : l.slice(c + 1).replace(/^ /, "");
    if (field === "data") data.push(value);
    else if (field === "id" && !value.includes("\0")) id = value;
    else if (field === "event") event = value;
    else if (field === "retry" && /^\d+$/.test(value)) retry = Number(value);
  };
  return (chunk: string) => {
    buf += chunk;
    let i: number;
    while ((i = buf.search(/\r\n|\r|\n/)) >= 0) {
      const nl = buf[i] === "\r" && buf[i + 1] === "\n" ? 2 : 1;
      line(buf.slice(0, i));
      buf = buf.slice(i + nl);
    }
  };
}

/** Open a desk's stream; returns a function that closes it. */
export function openLiveStream(deskId: string, h: LiveStreamHandlers, o: LiveStreamOptions = {}): () => void {
  const url = officeUrl(opPath("streamEvents", { desk_id: deskId }));
  const ctl = new AbortController();
  const doFetch = o.fetchImpl ?? ((...a: Parameters<typeof fetch>) => fetch(...a));
  const sleep = o.sleep ?? defaultSleep;
  let base = o.baseMs ?? 1000;
  const max = o.maxMs ?? 30_000;
  let cursor = o.cursor ?? null;
  let attempt = 0;
  const state = (s: LiveState, info: { attempt: number; delayMs?: number; status?: number } = { attempt }) => h.onState?.(s, info);

  (async () => {
    while (!ctl.signal.aborted) {
      state("connecting");
      let status: number | undefined;
      try {
        const res = await doFetch(url, {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
          headers: { accept: "text/event-stream", ...(cursor ? { "last-event-id": cursor } : {}) },
          signal: ctl.signal,
        });
        status = res.status;
        if (res.status === 401) {
          window.dispatchEvent(new Event(OFFICE_UNAUTHORIZED));
          return state("stopped", { attempt, status });
        }
        // Not a member, no such desk, or a malformed cursor: retrying cannot help.
        if (res.status === 400 || res.status === 403 || res.status === 404) return state("stopped", { attempt, status });
        if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
        state("open", { attempt, status });
        attempt = 0;
        const feed = sseParser((ev) => {
          if (ev.retry !== undefined) base = ev.retry;
          if (ev.id !== undefined && ev.id !== "") {
            cursor = ev.id;
            h.onCursor?.(ev.id);
          }
          if (!ev.data || (ev.event && ev.event !== "message")) return;
          try {
            h.onEvent(JSON.parse(ev.data) as DeskEvent);
          } catch {
            /* a malformed event is skipped; the cursor still moves past it */
          }
        });
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          feed(dec.decode(value, { stream: true }));
        }
      } catch {
        if (ctl.signal.aborted) return;
      }
      if (ctl.signal.aborted) return;
      const delayMs = backoffDelay(attempt, base, max, o.random);
      state("retrying", { attempt, delayMs, status });
      attempt += 1;
      await sleep(delayMs, ctl.signal);
    }
  })();
  return () => ctl.abort();
}

/** Cursor per desk for this page's lifetime, so a remount resumes where the last stream stopped. */
const cursors = new Map<string, string>();

/**
 * Subscribe a component to a desk's live events. `onEvent` may change between renders without reconnecting.
 * Pass a null desk to stay disconnected.
 */
export function useLiveStream(deskId: string | null | undefined, onEvent: (e: DeskEvent) => void, opts: Omit<LiveStreamOptions, "cursor"> = {}): { state: LiveState | "idle"; cursor: string | null } {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const optsRef = useRef(opts);
  optsRef.current = opts;
  const [state, setState] = useState<LiveState | "idle">("idle");
  const [cursor, setCursor] = useState<string | null>(deskId ? (cursors.get(deskId) ?? null) : null);
  useEffect(() => {
    if (!deskId) {
      setState("idle");
      return;
    }
    const close = openLiveStream(
      deskId,
      {
        onEvent: (e) => handler.current(e),
        onState: (s) => setState(s),
        onCursor: (id) => {
          cursors.set(deskId, id);
          setCursor(id);
        },
      },
      { ...optsRef.current, cursor: cursors.get(deskId) ?? null },
    );
    return close;
  }, [deskId]);
  return { state, cursor };
}
