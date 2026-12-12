// The Office API client: same-origin paths only, the CSRF header on writes, typed errors with Retry-After.
import { afterEach, describe, expect, it, vi } from "vitest";
import { call, OFFICE_UNAUTHORIZED, OfficeApiError, officeApi, officeUrl, opPath, parseRetryAfter } from "./api.ts";
import { operations } from "./contract.gen.ts";
import { errors, FakeServer } from "./test/harness.tsx";

afterEach(() => vi.unstubAllGlobals());

describe("Office API client", () => {
  it("maps contract paths onto /office on this origin and refuses anything that could leave it", () => {
    expect(officeUrl("/api/v1/me")).toBe("/office/api/v1/me");
    for (const bad of ["//evil.example/api/v1/me", "https://evil.example/api/v1/me", "/api/v1\\..\\x", "api/v1/me", "/auth/me", "/api/v2/me", "/api/v1/me\n"]) expect(() => officeUrl(bad), bad).toThrow();
  });

  it("fills operation paths from the contract, encoding every parameter", () => {
    expect(opPath("streamEvents", { desk_id: "dsk_purchasing" })).toBe("/api/v1/desks/dsk_purchasing/events/stream");
    expect(opPath("getFile", { desk_id: "dsk/../x", file_id: "fil 1" })).toBe("/api/v1/desks/dsk%2F..%2Fx/files/fil%201");
    expect(opPath("listDesks", {}, { limit: 5, cursor: null })).toBe("/api/v1/desks?limit=5");
    expect(() => opPath("getDesk", {})).toThrow(/desk_id/);
    // Every operation in the contract lives under /api/v1, so every call lands under /office/api/v1.
    for (const op of Object.values(operations)) expect(op.path.startsWith("/api/v1/")).toBe(true);
  });

  it("sends x-forge-csrf on every write and same-origin credentials on every call", async () => {
    const server = new FakeServer({
      "GET /office/api/v1/me": { body: {} },
      "POST /office/api/v1/feedback": { status: 201, body: { id: "fbk_1" } },
      "PATCH /office/api/v1/admin/users/usr_1": { body: {} },
      "DELETE /office/api/v1/auth/sessions/ses_1": { status: 204 },
    }).install();
    await call("getMe");
    await officeApi("POST", "/api/v1/feedback", { text: "x" });
    await officeApi("PATCH", "/api/v1/admin/users/usr_1", { disabled: true });
    await call("revokeSession", { session_id: "ses_1" });
    const [get, ...writes] = server.calls;
    expect(get!.headers["x-forge-csrf"]).toBeUndefined();
    for (const w of writes) expect(w.headers["x-forge-csrf"], w.method).toBe("1");
    for (const init of server.fetch.mock.calls.map((c) => c[1]!)) expect(init.credentials).toBe("same-origin");
  });

  it("turns error bodies into typed errors, reads Retry-After, and announces a lost session once", async () => {
    const server = new FakeServer({ "POST /office/api/v1/auth/login": errors.rateLimited("30"), "GET /office/api/v1/me": errors.notSignedIn() }).install();
    const e = (await call("login", undefined, { username: "a", password: "b" }, { quiet401: true }).catch((x: unknown) => x)) as OfficeApiError;
    expect(e).toBeInstanceOf(OfficeApiError);
    expect([e.status, e.code, e.retryAfter, e.has("rate_limited")]).toEqual([429, "rate_limited", 30, true]);
    let lost = 0;
    const on = () => (lost += 1);
    window.addEventListener(OFFICE_UNAUTHORIZED, on);
    await call("getMe").catch(() => {});
    await call("getMe", undefined, undefined, { quiet401: true }).catch(() => {});
    window.removeEventListener(OFFICE_UNAUTHORIZED, on);
    expect(lost).toBe(1);
    expect(server.calls).toHaveLength(3);
  });

  it("parses Retry-After as seconds or as an HTTP date", () => {
    expect(parseRetryAfter("120")).toBe(120);
    expect(parseRetryAfter(new Date(Date.UTC(2026, 11, 12, 10, 1, 0)).toUTCString(), Date.UTC(2026, 11, 12, 10, 0, 0))).toBe(60);
    expect(parseRetryAfter("soon")).toBeNull();
    expect(parseRetryAfter(null)).toBeNull();
  });
});
