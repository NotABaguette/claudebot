import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { nowIso } from "./http.ts";

// ---------- SQLite (node:sqlite) behind a small async D1-style interface ----------

export interface Stmt {
  bind(...args: unknown[]): Stmt;
  first<T = Record<string, unknown>>(): Promise<T | null>;
  all<T = Record<string, unknown>>(): Promise<{ results: T[] }>;
  run(): Promise<{ success: true; meta: { changes: number; last_row_id: number } }>;
}

export interface Db {
  prepare(sql: string): Stmt;
  exec(sql: string): Promise<void>;
}

class SqliteStmt implements Stmt {
  private args: unknown[] = [];
  private db: DatabaseSync;
  private sql: string;
  constructor(db: DatabaseSync, sql: string) {
    this.db = db;
    this.sql = sql;
  }
  bind(...args: unknown[]) {
    this.args = args.map((a) => (a === undefined ? null : typeof a === "boolean" ? (a ? 1 : 0) : a));
    return this;
  }
  async first<T>(): Promise<T | null> {
    return ((this.db.prepare(this.sql).get(...(this.args as never[])) as T) ?? null);
  }
  async all<T>(): Promise<{ results: T[] }> {
    return { results: this.db.prepare(this.sql).all(...(this.args as never[])) as T[] };
  }
  async run() {
    const r = this.db.prepare(this.sql).run(...(this.args as never[]));
    return { success: true as const, meta: { changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid) } };
  }
}

/** Open (or create) the database and apply any migrations not yet applied. */
export function openDb(path: string, migrationsDir = new URL("../migrations/", import.meta.url).pathname): Db {
  const db = new DatabaseSync(path);
  db.exec("PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 5000; PRAGMA foreign_keys = ON;");
  db.exec("CREATE TABLE IF NOT EXISTS _migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)");
  const done = new Set((db.prepare("SELECT name FROM _migrations").all() as { name: string }[]).map((r) => r.name));
  for (const name of readdirSync(migrationsDir).filter((f) => f.endsWith(".sql")).sort()) {
    if (done.has(name)) continue;
    db.exec("BEGIN");
    try {
      db.exec(readFileSync(join(migrationsDir, name), "utf8"));
      db.prepare("INSERT INTO _migrations (name, applied_at) VALUES (?, ?)").run(name, nowIso());
      db.exec("COMMIT");
    } catch (e) {
      db.exec("ROLLBACK");
      throw e;
    }
  }
  return {
    prepare: (sql: string) => new SqliteStmt(db, sql),
    exec: async (sql: string) => void db.exec(sql),
  };
}

// ---------- helpers ----------

export async function kvGet(db: Db, key: string): Promise<string | null> {
  const row = await db.prepare("SELECT value FROM kv WHERE key = ?").bind(key).first<{ value: string }>();
  return row?.value ?? null;
}

export async function kvSet(db: Db, key: string, value: string): Promise<void> {
  await db
    .prepare("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    .bind(key, value)
    .run();
}

export type FeedListener = (chatId: string | null, kind: string, data: unknown) => void;
const feedListeners = new Map<Db, Set<FeedListener>>();

/** Other surfaces (Telegram) see every feed item as it is written. Returns an unsubscribe. */
export function onFeed(db: Db, fn: FeedListener): () => void {
  const set = feedListeners.get(db) ?? new Set();
  set.add(fn);
  feedListeners.set(db, set);
  return () => set.delete(fn);
}

export async function addFeed(db: Db, chatId: string | null, kind: string, data: unknown): Promise<void> {
  await db
    .prepare("INSERT INTO feed (chat_id, kind, json, created_at) VALUES (?, ?, ?, ?)")
    .bind(chatId, kind, JSON.stringify(data), nowIso())
    .run();
  for (const fn of feedListeners.get(db) ?? []) {
    try {
      fn(chatId, kind, data);
    } catch (e) {
      console.warn("feed listener failed", e);
    }
  }
}

export function newId(prefix: string): string {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(12));
  return prefix + "_" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export interface BotRecord {
  id: string;
  name: string;
  emoji?: string;
  role: string;
  instructions?: string;
  mode?: "fast" | "build" | "deep";
  webSearch?: boolean;
  learning?: { memory?: "auto" | "ask" | "off"; skills?: "auto" | "ask" | "off" };
  /** Machine access: askRisky (default) | free | askAlways | off. */
  machine?: CommandPolicy;
}

export type CommandPolicy = "askRisky" | "free" | "askAlways" | "off";

export interface ChatRecord {
  id: string;
  title: string;
  botIds: string[];
  leadId?: string;
  goal?: string;
  repo?: { url: string; branch?: string };
  /** How the team is laid out (architect.ts): kept so it can be shown, and redesigned later. */
  layout?: TeamLayout;
  /** false: bots are not given a turn when a background run they started ends (they still see its result next time). */
  wake?: boolean;
  /**
   * Who answers a message that names nobody, in a team. "all" (the default): the Lead first, then every teammate
   * has the floor and speaks if it has something of its own. "lead": only the Lead, and whoever it hands work to.
   */
  talk?: "all" | "lead";
  /**
   * YOLO mode: the user has chosen not to be asked in this chat. Commands, file changes and connected-service
   * tools that would wait for approval go ahead, and the bots are told not to stop for questions. What the user
   * set explicitly still holds: their block and ask-first rules, tools turned off, bots with no machine access.
   */
  yolo?: boolean;
  /**
   * This chat's override of the owner's model settings, per tier (modelsettings.ts): effort, thinking, thinking
   * display and reply limit. Set with PUT /chats/:id/tuning; kept when a client saves the chat without it.
   */
  tuning?: Partial<Record<"fast" | "build" | "deep", { effort?: "low" | "medium" | "high" | "xhigh" | "max"; thinking?: "adaptive" | "off"; display?: "summarized" | "omitted"; maxOutputTokens?: number }>>;
}

/** Whether YOLO mode is on for a chat right now (read at each action, so turning it off takes effect at once). */
export async function chatYolo(db: Db, chatId: string): Promise<boolean> {
  return (await getChat(db, chatId))?.chat.yolo === true;
}

/** A team's layout: how its work is split, checked, written down and scheduled. */
export interface TeamLayout {
  shape: "one_bot" | "lead_and_specialists" | "pipeline" | "parallel_then_merge" | "maker_and_checker" | "custom";
  /** The layout in a few plain words. */
  shapeName: string;
  why: string;
  /** One typical piece of work, step by step. */
  flow: { who: string; does: string; then: string }[];
  /** Where finished work is checked, and by whom. */
  checks: { what: string; by: string; when: string }[];
  /** The files the team keeps in its shared memory. */
  state: { path: string; purpose: string; /** The one member who writes it. */ owner?: string; startsAs: string }[];
  heartbeat: "off" | "30m" | "1h" | "4h";
  heartbeatWhy: string;
  schedules: { title: string; cron: string; task: string }[];
  risks: { risk: string; guard: string }[];
  alternatives: { option: string; tradeoff: string }[];
  cost: "light" | "moderate" | "heavy";
  costWhy: string;
}

export interface BotRow {
  id: string;
  json: string;
}

export async function getBot(db: Db, id: string): Promise<{ bot: BotRecord; row: BotRow } | null> {
  const row = await db.prepare("SELECT * FROM bots WHERE id = ?").bind(id).first<BotRow>();
  return row ? { bot: JSON.parse(row.json) as BotRecord, row } : null;
}

export interface ChatRow {
  id: string;
  json: string;
}

export async function getChat(db: Db, id: string): Promise<{ chat: ChatRecord; row: ChatRow } | null> {
  const row = await db.prepare("SELECT * FROM chats WHERE id = ?").bind(id).first<ChatRow>();
  return row ? { chat: JSON.parse(row.json) as ChatRecord, row } : null;
}
