import type Anthropic from "@anthropic-ai/sdk";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Approvals } from "../src/approvals.ts";
import { review } from "../src/reviewer.ts";
import { Brain } from "../src/brain.ts";
import { type Ctx, newBus } from "../src/context.ts";
import { openDb } from "../src/db.ts";
import type { Env } from "../src/env.ts";
import { LocalRuntime } from "../src/machine.ts";
import { Meter } from "../src/meter.ts";
import { RunTokens } from "../src/runproxy.ts";

export const APP_TOKEN = "test-token-0123456789abcdefghijkl";

export interface Harness {
  ctx: Ctx;
  dataDir: string;
  pending: Promise<unknown>[];
  messageReplies: unknown[];
  calls: { method: string; args: unknown[] }[];
  /** Read a brain file from disk (undefined when missing). */
  file(store: string, path: string): string | undefined;
  settle(): Promise<void>;
}

export function makeHarness(opts: { approvalTimeoutMs?: number } = {}): Harness {
  const dataDir = mkdtempSync(join(tmpdir(), "forge-test-"));
  const db = openDb(join(dataDir, "forge.db"));
  const env: Env = {
    DB: db,
    ANTHROPIC_API_KEY: "sk-ant-test",
    APP_TOKEN,
    DATA_DIR: dataDir,
    RUNTIME: "local",
    WORKSPACE_IMAGE: "forge-workspace:latest",
    ANTHROPIC_BASE_URL: "https://api.anthropic.com",
  };
  const messageReplies: unknown[] = [];
  const calls: Harness["calls"] = [];
  const client = {
    messages: {
      create: async (p: unknown) => {
        calls.push({ method: "messages.create", args: [p] });
        const next = messageReplies.shift();
        if (!next) throw new Error("no scripted reply");
        return next;
      },
    },
  } as unknown as Anthropic;
  const bus = newBus();
  const pending: Promise<unknown>[] = [];
  const ctx: Ctx = {
    env,
    db,
    client,
    brain: new Brain(join(dataDir, "brain"), db),
    runtime: new LocalRuntime(dataDir),
    approvals: new Approvals(db, env, bus, opts.approvalTimeoutMs),
    bus,
    runTokens: new RunTokens(),
    meter: new Meter(db, bus, env),
    agentBin: "/opt/forge/bin/claude",
    internalUrl: "http://127.0.0.1:9",
    defer: (p) => void pending.push(p),
  };
  // as the server does: with Auto review on, the reviewer is consulted before the user is asked
  ctx.approvals.reviewer = (r) => review(ctx, r);
  return {
    ctx,
    dataDir,
    pending,
    messageReplies,
    calls,
    file(store, path) {
      try {
        return readFileSync(join(dataDir, "brain", store, path), "utf8");
      } catch {
        return undefined;
      }
    },
    async settle() {
      while (pending.length) await pending.shift();
    },
  };
}

export function jsonReply(obj: unknown) {
  return { stop_reason: "end_turn", content: [{ type: "text", text: JSON.stringify(obj) }] };
}

export function req(method: string, path: string, body?: unknown, token: string | null = APP_TOKEN): Request {
  return new Request(`https://forge.test${path}`, {
    method,
    headers: { "content-type": "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

/** Read an SSE response to the end and return the parsed data events. */
export async function sse(res: Response): Promise<any[]> {
  const text = await res.text();
  return text
    .split("\n\n")
    .flatMap((block) => block.split("\n").filter((l) => l.startsWith("data: ")).map((l) => JSON.parse(l.slice(6))));
}

export async function until(cond: () => boolean | Promise<boolean>, ms = 3000): Promise<void> {
  const end = Date.now() + ms;
  while (!(await cond())) {
    if (Date.now() > end) throw new Error("timed out waiting");
    await new Promise((r) => setTimeout(r, 10));
  }
}
