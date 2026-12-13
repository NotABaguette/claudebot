import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { type TeamBox, hostPath, writeText } from "../src/machine.ts";

let root: string;
let ws: string;
let outside: string;
const box = () => ({ hostDir: ws, workspaceRoot: "/workspace", memoryRoot: "/mnt/memory" }) as unknown as TeamBox;

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "forge-hostpath-"));
  ws = join(root, "ws");
  outside = join(root, "outside");
  mkdirSync(ws);
  mkdirSync(outside);
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

describe("hostPath and writeText with symlinks", () => {
  it("refuses a write through a dangling symlink that points outside", () => {
    symlinkSync(join(outside, "planted.txt"), join(ws, "link.txt"));
    expect(() => writeText(hostPath(box(), "/workspace/link.txt", []).full, "x")).toThrow(/broken symlink/);
    expect(existsSync(join(outside, "planted.txt"))).toBe(false);
  });

  it("refuses a dangling symlinked folder on the way", () => {
    symlinkSync(join(outside, "newdir"), join(ws, "d"));
    expect(() => hostPath(box(), "/workspace/d/f.txt", [])).toThrow(/broken symlink/);
    expect(existsSync(join(outside, "newdir"))).toBe(false);
  });

  it("refuses a live symlink out of the workspace", () => {
    writeFileSync(join(outside, "secret"), "s");
    symlinkSync(join(outside, "secret"), join(ws, "s"));
    expect(() => hostPath(box(), "/workspace/s", [])).toThrow(/escapes/);
  });

  it("still writes plain files, new folders and links that stay inside", () => {
    writeText(hostPath(box(), "/workspace/a/b/c.txt", []).full, "hello");
    expect(readFileSync(join(ws, "a/b/c.txt"), "utf8")).toBe("hello");
    writeFileSync(join(ws, "real.txt"), "old");
    symlinkSync(join(ws, "real.txt"), join(ws, "alias.txt"));
    expect(writeText(hostPath(box(), "/workspace/alias.txt", []).full, "new").created).toBe(false);
    expect(readFileSync(join(ws, "real.txt"), "utf8")).toBe("new");
  });
});
