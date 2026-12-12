// useLiveStream: the desk's server-sent events, resumed with Last-Event-ID after every drop, with backoff.
import { afterEach, describe, expect, it, vi } from "vitest";
import { OFFICE_UNAUTHORIZED } from "./api.ts";
import type { Event as DeskEvent } from "./contract.gen.ts";
import { backoffDelay, openLiveStream, sseParser, useLiveStream } from "./components/useLiveStream.ts";
import { example, FakeServer, render, unmount, waitFor } from "./test/harness.tsx";

afterEach(async () => {
  await unmount();
  vi.unstubAllGlobals();
});

const STREAM = "/office/api/v1/desks/dsk_purchasing/events/stream";
const ev = (name: string, seq: number) => ({ ...example<DeskEvent>("event", name), seq, desk_id: "dsk_purchasing" });

/** A text/event-stream body sent in deliberately awkward chunks (split mid-line, CRLF and LF mixed). */
function sse(events: { seq: number; data: unknown }[], extra = ""): ReadableStream<Uint8Array> {
  const text = `: hello\n${extra}` + events.map((e) => `id: ${e.seq}\r\nevent: message\r\ndata: ${JSON.stringify(e.data)}\r\n\r\n`).join("");
  const enc = new TextEncoder();
  const chunks = text.match(/[\s\S]{1,17}/g) ?? [];
  return new ReadableStream({
    start(c) {
      for (const ch of chunks) c.enqueue(enc.encode(ch));
      c.close();
    },
  });
}

describe("live stream", () => {
  it("parses event streams split anywhere", () => {
    const got: unknown[] = [];
    const feed = sseParser((e) => got.push(e));
    feed("id: 4\nda");
    feed("ta: {\"a\":1}\r\n");
    feed("data: more\r");
    feed("\n\n: comment\nretry: 2500\n\n");
    expect(got).toEqual([{ id: "4", event: undefined, data: '{"a":1}\nmore', retry: undefined }]);
    // retry alone carries no data and no id: nothing to emit.
  });

  it("resumes after the last seq with Last-Event-ID, backs off with jitter on errors, and stops on 401", async () => {
    const server = new FakeServer();
    let n = 0;
    server.on(`GET ${STREAM}`, () => {
      n += 1;
      if (n === 1) return { status: 200, raw: sse([{ seq: 7, data: ev("Event.change_set_state_changed", 7) }, { seq: 8, data: ev("Event.feedback_created", 8) }]), headers: { "content-type": "text/event-stream" } };
      if (n === 2) return { status: 503, body: { code: "unavailable", message: "restarting" } };
      if (n === 3) return { status: 200, raw: sse([{ seq: 9, data: ev("Event.system_updated", 9) }]), headers: { "content-type": "text/event-stream" } };
      return { status: 401, body: { code: "unauthorized", message: "Not signed in." } };
    });
    const events: DeskEvent[] = [];
    const states: string[] = [];
    const delays: number[] = [];
    let unauthorized = 0;
    const onUnauth = () => (unauthorized += 1);
    window.addEventListener(OFFICE_UNAUTHORIZED, onUnauth);
    openLiveStream(
      "dsk_purchasing",
      { onEvent: (e) => events.push(e), onState: (s) => states.push(s) },
      { fetchImpl: server.fetch as unknown as typeof fetch, random: () => 1, sleep: async (ms) => void delays.push(ms) },
    );
    await waitFor(() => states.at(-1) === "stopped");
    window.removeEventListener(OFFICE_UNAUTHORIZED, onUnauth);

    expect(events.map((e) => e.seq)).toEqual([7, 8, 9]);
    expect(events[1]!.type).toBe("feedback.created");
    const sent = server.calls.map((c) => c.headers["last-event-id"]);
    expect(sent).toEqual([undefined, "8", "8", "9"]);
    expect(server.calls.every((c) => c.url === STREAM && c.headers.accept === "text/event-stream")).toBe(true);
    // Attempt counter: reset after a successful open, grows across consecutive failures.
    expect(delays).toEqual([1000, 2000, 1000]);
    expect(states).toEqual(["connecting", "open", "retrying", "connecting", "retrying", "connecting", "open", "retrying", "connecting", "stopped"]);
    expect(unauthorized).toBe(1);
  });

  it("caps the backoff and never waits less than half the step", () => {
    expect(backoffDelay(0, 1000, 30_000, () => 0)).toBe(500);
    expect(backoffDelay(3, 1000, 30_000, () => 1)).toBe(8000);
    expect(backoffDelay(10, 1000, 30_000, () => 1)).toBe(30_000);
    expect(backoffDelay(99, 1000, 30_000, () => 0.5)).toBe(22_500);
  });

  it("does not retry a desk the person is not on (404)", async () => {
    const server = new FakeServer({ [`GET ${STREAM}`]: { status: 404, body: { code: "not_found", message: "no" } } });
    const states: string[] = [];
    openLiveStream("dsk_purchasing", { onEvent: () => {}, onState: (s) => states.push(s) }, { fetchImpl: server.fetch as unknown as typeof fetch, sleep: async () => {} });
    await waitFor(() => states.at(-1) === "stopped");
    expect(server.calls).toHaveLength(1);
  });

  it("as a hook: delivers events, keeps the cursor across a remount, and closes on unmount", async () => {
    const server = new FakeServer().install();
    let n = 0;
    server.on(`GET ${STREAM}`, () => {
      n += 1;
      // The second connection (after remount) is held open until the test ends.
      if (n >= 2) return { status: 200, raw: new ReadableStream({ start() {} }), headers: { "content-type": "text/event-stream" } };
      return { status: 200, raw: sse([{ seq: 41, data: ev("Event.system_updated", 41) }]), headers: { "content-type": "text/event-stream" } };
    });
    const seen: number[] = [];
    function Probe() {
      const { cursor } = useLiveStream("dsk_purchasing", (e) => seen.push(e.seq), { sleep: () => new Promise(() => {}) });
      return <span data-cursor={cursor ?? ""} />;
    }
    await render(<Probe />);
    await waitFor(() => document.querySelector('[data-cursor="41"]'));
    expect(seen).toEqual([41]);
    await unmount();
    await render(<Probe />);
    await waitFor(() => server.calls.length === 2);
    expect(server.calls[1]!.headers["last-event-id"]).toBe("41");
    expect(server.calls.every((c) => c.url.startsWith("/office/api/v1/"))).toBe(true);
  });
});
