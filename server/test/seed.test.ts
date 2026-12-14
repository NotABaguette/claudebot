import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { coeditOnly, editorSettings } from "../src/coedit.ts";
import { nextcloudPassword, nextcloudView } from "../src/officedesk.ts";
import { importOfficeSeed, parseSeed, seedPath } from "../src/seed.ts";
import { type Harness, makeHarness } from "./helpers.ts";

/** The installer's one-shot seed (forge-office.sh seed_forge): into the vault, then gone; the same values change nothing. */

const SECRET = "seed-jwt-0123456789-abcdefghijklmnopqrstu";
let h: Harness;
const seed = (body: string) => {
  mkdirSync(join(h.ctx.env.DATA_DIR, "config"), { recursive: true });
  writeFileSync(seedPath(h.ctx.env.DATA_DIR), body, { mode: 0o600 });
};
const full = (pw: string) =>
  `ONLYOFFICE_JWT_SECRET=${SECRET}\nNEXTCLOUD_URL=http://127.0.0.1:8080\nNEXTCLOUD_USER=forgedesk\nNEXTCLOUD_APP_PASSWORD=${pw}\nNEXTCLOUD_ROOT=/AI Workspace\n`;

beforeEach(() => {
  h = makeHarness();
  h.ctx.env.DESK_URL = "http://127.0.0.1:8790";
});

describe("installer seed", () => {
  it("parses KEY=VALUE lines only", () => {
    expect(parseSeed("A_B=1\n# x\nbad line\nNEXTCLOUD_ROOT=/AI Workspace\r\n")).toEqual({ A_B: "1", NEXTCLOUD_ROOT: "/AI Workspace" });
  });

  it("does nothing without a seed file", async () => {
    expect(await importOfficeSeed(h.ctx)).toEqual({ found: false, editor: "none", nextcloud: "none", connection: "none" });
  });

  it("moves the secret and the account into the vault, adds the office connection, and deletes the file", async () => {
    seed(full("app-pw-1"));
    const r = await importOfficeSeed(h.ctx);
    expect(r).toEqual({ found: true, editor: "set", nextcloud: "set", connection: "added" });
    expect(existsSync(seedPath(h.ctx.env.DATA_DIR))).toBe(false);
    expect(editorSettings(h.ctx.env).secret).toBe(SECRET);
    expect(readFileSync(join(h.ctx.env.DATA_DIR, "office", "onlyoffice.json"), "utf8")).not.toContain(SECRET);
    expect(nextcloudView(h.ctx.env)).toMatchObject({ url: "http://127.0.0.1:8080", user: "forgedesk", root: "/AI Workspace" });
    expect(nextcloudPassword(h.ctx.env)).toBe("app-pw-1");
    expect(readFileSync(join(h.ctx.env.DATA_DIR, "office", "nextcloud.json"), "utf8")).not.toContain("app-pw-1");
    const conn = await h.ctx.db.prepare("SELECT name FROM connections WHERE name = 'office'").first();
    expect(conn).toBeTruthy();
    expect(existsSync(join(h.ctx.env.DATA_DIR, "office", "desk-access", "token.sha256"))).toBe(true);
  });

  it("is idempotent: the same seed again changes nothing and keeps the connection's token", async () => {
    seed(full("app-pw-1"));
    await importOfficeSeed(h.ctx);
    const hash = readFileSync(join(h.ctx.env.DATA_DIR, "office", "desk-access", "token.sha256"), "utf8");
    seed(full("app-pw-1"));
    expect(await importOfficeSeed(h.ctx)).toEqual({ found: true, editor: "same", nextcloud: "same", connection: "kept" });
    expect(readFileSync(join(h.ctx.env.DATA_DIR, "office", "desk-access", "token.sha256"), "utf8")).toBe(hash);
    // a new app password (the installer re-created a revoked one) replaces the old
    seed(full("app-pw-2"));
    expect((await importOfficeSeed(h.ctx)).nextcloud).toBe("set");
    expect(nextcloudPassword(h.ctx.env)).toBe("app-pw-2");
    expect(editorSettings(h.ctx.env).secret).toBe(SECRET);
  });

  it("rejects a short JWT secret and keeps the file for the next start", async () => {
    seed("ONLYOFFICE_JWT_SECRET=short\n");
    await expect(importOfficeSeed(h.ctx)).rejects.toThrow();
    expect(existsSync(seedPath(h.ctx.env.DATA_DIR))).toBe(true);
  });
});

describe("co-editing socket", () => {
  it("answers only ONLYOFFICE's file and callback routes", () => {
    expect(coeditOnly("/coedit/file/ced_0123abcd", "GET")).toBe(true);
    expect(coeditOnly("/coedit/callback/ced_0123abcd", "POST")).toBe(true);
    for (const [p, m] of [
      ["/coedit/file/ced_0123abcd", "POST"],
      ["/coedit/callback/ced_0123abcd", "GET"],
      ["/coedit/open", "POST"],
      ["/coedit/queue", "GET"],
      ["/coedit/file/ced_01/../../auth", "GET"],
      ["/settings/office/editor", "GET"],
      ["/health", "GET"],
      ["/coedit/file/ced_0123abcd/x", "GET"],
    ]) expect(coeditOnly(p, m), p + " " + m).toBe(false);
  });
});
