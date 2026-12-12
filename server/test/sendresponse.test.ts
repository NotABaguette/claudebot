import { createServer, request as httpRequest } from "node:http";
import type { AddressInfo } from "node:net";
import { describe, expect, it } from "vitest";
import { sendResponse } from "../src/main.ts";

describe("sendResponse", () => {
  it("keeps every Set-Cookie line, not only the last", async () => {
    const server = createServer((_req, res) => {
      const headers = new Headers({ "content-type": "text/plain" });
      headers.append("set-cookie", "a=1; Path=/; HttpOnly");
      headers.append("set-cookie", "b=2; Path=/; HttpOnly");
      void sendResponse(res, new Response("ok", { headers }));
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const { port } = server.address() as AddressInfo;
    try {
      const cookies = await new Promise<string[]>((resolve, reject) => {
        const req = httpRequest({ host: "127.0.0.1", port, path: "/" }, (res) => {
          res.resume();
          res.on("end", () => resolve(res.headers["set-cookie"] ?? []));
        });
        req.on("error", reject);
        req.end();
      });
      expect(cookies).toEqual(["a=1; Path=/; HttpOnly", "b=2; Path=/; HttpOnly"]);
    } finally {
      await new Promise((r) => server.close(r));
    }
  });
});
