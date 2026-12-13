import { createServer } from "node:http";
import { connect } from "node:net";
import type { AddressInfo } from "node:net";
import { describe, expect, it } from "vitest";
import { requestUrl, safeListener, sendResponse, toRequest } from "../src/main.ts";

/** Send raw bytes and return the raw response (no HTTP client: it would refuse to send a bad Host). */
function raw(port: number, text: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const s = connect(port, "127.0.0.1", () => s.write(text));
    let out = "";
    s.on("data", (d) => (out += d.toString()));
    s.on("end", () => resolve(out));
    s.on("close", () => resolve(out));
    s.on("error", reject);
  });
}

describe("malformed requests", () => {
  it("requestUrl returns null instead of throwing", () => {
    expect(requestUrl("/x", "http://a b")).toBeNull();
    expect(requestUrl("/x?y=1", "http://example.com")?.pathname).toBe("/x");
  });

  it("answers a bad Host header 400 and keeps serving", async () => {
    const server = createServer(
      safeListener(async (req, res) => {
        const request = toRequest(req, res, `http://${req.headers.host ?? "localhost"}`);
        await sendResponse(res, new Response(new URL(request.url).pathname));
      }),
    );
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const { port } = server.address() as AddressInfo;
    try {
      const bad = await raw(port, "GET / HTTP/1.1\r\nHost: a b\r\nConnection: close\r\n\r\n");
      expect(bad).toMatch(/^HTTP\/1\.1 400/);
      const good = await raw(port, "GET /ok HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
      expect(good).toMatch(/^HTTP\/1\.1 200/);
      expect(good).toContain("/ok");
    } finally {
      await new Promise((r) => server.close(r));
    }
  });

  it("answers a handler crash 500 instead of an unhandled rejection", async () => {
    const server = createServer(
      safeListener(async () => {
        throw new Error("boom");
      }),
    );
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const { port } = server.address() as AddressInfo;
    try {
      expect(await raw(port, "GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")).toMatch(/^HTTP\/1\.1 500/);
    } finally {
      await new Promise((r) => server.close(r));
    }
  });
});
