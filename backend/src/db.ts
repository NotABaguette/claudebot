import { nowIso } from "./http";

export async function kvGet(db: D1Database, key: string): Promise<string | null> {
  const row = await db.prepare("SELECT value FROM kv WHERE key = ?").bind(key).first<{ value: string }>();
  return row?.value ?? null;
}

export async function kvSet(db: D1Database, key: string, value: string): Promise<void> {
  await db
    .prepare("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    .bind(key, value)
    .run();
}

export async function addFeed(db: D1Database, chatId: string | null, kind: string, data: unknown): Promise<void> {
  await db
    .prepare("INSERT INTO feed (chat_id, kind, json, created_at) VALUES (?, ?, ?, ?)")
    .bind(chatId, kind, JSON.stringify(data), nowIso())
    .run();
}

export function newId(prefix: string): string {
  const bytes = crypto.getRandomValues(new Uint8Array(12));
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
}

export interface ChatRecord {
  id: string;
  title: string;
  botIds: string[];
  leadId?: string;
  goal?: string;
  repo?: { url: string; branch?: string };
}

export interface BotRow {
  id: string;
  json: string;
  agent_id: string | null;
  agent_version: number | null;
  memory_store_id: string | null;
}

export async function getBot(db: D1Database, id: string): Promise<{ bot: BotRecord; row: BotRow } | null> {
  const row = await db.prepare("SELECT * FROM bots WHERE id = ?").bind(id).first<BotRow>();
  return row ? { bot: JSON.parse(row.json) as BotRecord, row } : null;
}

export interface ChatRow {
  id: string;
  json: string;
  lead_agent_id: string | null;
  lead_agent_version: number | null;
  team_store_id: string | null;
}

export async function getChat(db: D1Database, id: string): Promise<{ chat: ChatRecord; row: ChatRow } | null> {
  const row = await db.prepare("SELECT * FROM chats WHERE id = ?").bind(id).first<ChatRow>();
  return row ? { chat: JSON.parse(row.json) as ChatRecord, row } : null;
}
