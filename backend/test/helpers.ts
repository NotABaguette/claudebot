import Anthropic from "@anthropic-ai/sdk";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import type { Env } from "../src/env";

// ---------- D1 shim over node:sqlite ----------

class Stmt {
  private args: unknown[] = [];
  constructor(private db: DatabaseSync, private sql: string) {}
  bind(...args: unknown[]) {
    this.args = args.map((a) => (a === undefined ? null : typeof a === "boolean" ? (a ? 1 : 0) : a));
    return this;
  }
  async first<T>(): Promise<T | null> {
    const row = this.db.prepare(this.sql).get(...(this.args as never[]));
    return (row as T) ?? null;
  }
  async all<T>(): Promise<{ results: T[] }> {
    return { results: this.db.prepare(this.sql).all(...(this.args as never[])) as T[] };
  }
  async run() {
    const r = this.db.prepare(this.sql).run(...(this.args as never[]));
    return { success: true, meta: { changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid) } };
  }
}

export function makeD1(): D1Database {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("../migrations/0001_init.sql", import.meta.url), "utf8"));
  return {
    prepare: (sql: string) => new Stmt(db, sql),
    batch: async (stmts: Stmt[]) => Promise.all(stmts.map((s) => s.run())),
    exec: async (sql: string) => {
      db.exec(sql);
      return { count: 0, duration: 0 };
    },
  } as unknown as D1Database;
}

export const APP_TOKEN = "test-token-0123456789abcdefghijkl";
export const WEBHOOK_KEY = "whsec_" + Buffer.from("0123456789abcdef0123456789abcdef").toString("base64");

export function makeEnv(db = makeD1()): Env {
  return { DB: db, ANTHROPIC_API_KEY: "sk-ant-test", APP_TOKEN, ANTHROPIC_WEBHOOK_SIGNING_KEY: WEBHOOK_KEY };
}

// ---------- fake Anthropic client ----------

interface Mem {
  id: string;
  store: string;
  path: string;
  content: string;
  versionId: string;
  deleted?: boolean;
}
interface Ver {
  id: string;
  memory_id: string;
  memory_store_id: string;
  operation: "created" | "modified" | "deleted";
  content: string | null;
  path: string;
  created_at: string;
  redacted?: boolean;
}

let seq = 0;
const nid = (p: string) => `${p}_${(++seq).toString().padStart(6, "0")}`;
let clock = Date.parse("2026-12-01T00:00:00Z");
const tick = () => new Date((clock += 1000)).toISOString();

async function* iter<T>(items: T[]) {
  for (const i of items) yield i;
}

export interface Fake {
  client: Anthropic;
  mems: Map<string, Mem>;
  versions: Ver[];
  stores: Map<string, { id: string; name: string }>;
  messageReplies: unknown[];
  calls: { method: string; args: unknown[] }[];
  sessionEvents: Map<string, Record<string, unknown>[]>;
  file(storeName: string, path: string): Mem | undefined;
}

export function makeFake(): Fake {
  const mems = new Map<string, Mem>();
  const versions: Ver[] = [];
  const stores = new Map<string, { id: string; name: string }>();
  const messageReplies: unknown[] = [];
  const calls: Fake["calls"] = [];
  const sessionEvents = new Map<string, Record<string, unknown>[]>();
  const log = (method: string, ...args: unknown[]) => calls.push({ method, args });
  const real = new Anthropic({ apiKey: "x" });

  const addVersion = (m: Mem, op: Ver["operation"]) => {
    const v: Ver = { id: nid("memver"), memory_id: m.id, memory_store_id: m.store, operation: op, content: op === "deleted" ? null : m.content, path: m.path, created_at: tick() };
    versions.push(v);
    m.versionId = v.id;
    return v;
  };
  const view = (m: Mem) => ({ type: "memory", id: m.id, path: m.path, content: m.content, memory_version_id: m.versionId, memory_store_id: m.store });

  const client = {
    beta: {
      memoryStores: {
        create: async (p: { name: string }) => {
          log("memoryStores.create", p);
          const s = { id: nid("memstore"), name: p.name };
          stores.set(s.id, s);
          return s;
        },
        memories: {
          list: (storeId: string, p: { path_prefix?: string }) =>
            iter([...mems.values()].filter((m) => m.store === storeId && !m.deleted && m.path.startsWith(p?.path_prefix ?? "/")).map(view)),
          create: async (storeId: string, p: { path: string; content: string }) => {
            log("memories.create", storeId, p);
            if ([...mems.values()].some((m) => m.store === storeId && m.path === p.path && !m.deleted)) throw new Error("409");
            const m: Mem = { id: nid("mem"), store: storeId, path: p.path, content: p.content, versionId: "" };
            mems.set(m.id, m);
            addVersion(m, "created");
            return view(m);
          },
          update: async (id: string, p: { content: string }) => {
            log("memories.update", id, p);
            const m = mems.get(id)!;
            m.content = p.content;
            addVersion(m, "modified");
            return view(m);
          },
          delete: async (id: string) => {
            log("memories.delete", id);
            const m = mems.get(id);
            if (!m || m.deleted) throw new Error("404");
            m.deleted = true;
            addVersion(m, "deleted");
            return { id, type: "memory_deleted" };
          },
        },
        memoryVersions: {
          list: (storeId: string, p: { memory_id?: string; "created_at[gte]"?: string }) =>
            iter(
              versions.filter(
                (v) => v.memory_store_id === storeId && (!p?.memory_id || v.memory_id === p.memory_id) && (!p?.["created_at[gte]"] || v.created_at >= p["created_at[gte]"]),
              ),
            ),
          retrieve: async (id: string) => {
            const v = versions.find((x) => x.id === id)!;
            return { ...v, content: v.redacted ? null : v.content };
          },
          redact: async (id: string) => {
            log("memoryVersions.redact", id);
            const v = versions.find((x) => x.id === id)!;
            v.redacted = true;
            v.content = null;
            return v;
          },
        },
      },
      agents: {
        create: async (p: unknown) => {
          log("agents.create", p);
          return { id: nid("agent"), version: 1 };
        },
        update: async (id: string, p: unknown) => {
          log("agents.update", id, p);
          return { id, version: 2 };
        },
      },
      environments: {
        create: async (p: unknown) => {
          log("environments.create", p);
          return { id: nid("env") };
        },
      },
      sessions: {
        create: async (p: unknown) => {
          log("sessions.create", p);
          return { id: nid("sesn") };
        },
        events: {
          list: (id: string) => iter(sessionEvents.get(id) ?? []),
          send: async (id: string, p: unknown) => {
            log("sessions.events.send", id, p);
            return {};
          },
        },
      },
      deployments: {
        create: async (p: unknown) => {
          log("deployments.create", p);
          return { id: nid("depl"), schedule: { upcoming_runs_at: ["2026-12-08T09:00:00Z"] } };
        },
        pause: async (id: string) => log("deployments.pause", id),
        unpause: async (id: string) => log("deployments.unpause", id),
        archive: async (id: string) => log("deployments.archive", id),
        run: async (id: string) => log("deployments.run", id),
      },
      deploymentRuns: {
        retrieve: async (id: string) => ({ id, session_id: "sesn_routine", deployment_id: "depl_x", created_at: tick() }),
      },
      webhooks: real.beta.webhooks,
      messages: {
        create: () => {
          throw new Error("use proxy tests");
        },
      },
    },
    messages: {
      create: async (p: unknown) => {
        log("messages.create", p);
        const next = messageReplies.shift();
        if (!next) throw new Error("no scripted reply");
        return next;
      },
    },
  } as unknown as Anthropic;

  return {
    client,
    mems,
    versions,
    stores,
    messageReplies,
    calls,
    sessionEvents,
    file(storeName: string, path: string) {
      const s = [...stores.values()].find((x) => x.name === storeName);
      return [...mems.values()].find((m) => m.store === s?.id && m.path === path && !m.deleted);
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

/** Sign a webhook payload the way Anthropic does (Standard Webhooks). */
export async function signedWebhook(payload: unknown, id = "msg_" + Math.random().toString(36).slice(2)): Promise<Request> {
  const body = JSON.stringify(payload);
  const ts = Math.floor(Date.now() / 1000).toString();
  const key = Buffer.from(WEBHOOK_KEY.slice(6), "base64");
  const { createHmac } = await import("node:crypto");
  const sig = createHmac("sha256", key).update(`${id}.${ts}.${body}`).digest("base64");
  return new Request("https://forge.test/webhook", {
    method: "POST",
    headers: { "content-type": "application/json", "webhook-id": id, "webhook-timestamp": ts, "webhook-signature": `v1,${sig}` },
    body,
  });
}
