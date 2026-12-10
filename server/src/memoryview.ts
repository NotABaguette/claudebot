import { audit } from "./audit.ts";
import { MAX_MEMORY_BYTES, ensureStore, listFiles, normPath, readFile } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { getBot, getChat } from "./db.ts";
import { bad, notFound } from "./http.ts";
import { applyOp } from "./learning.ts";

/**
 * A team's memory, as the user sees it: what the team shares (its working agreement, plan, findings), what each
 * bot keeps for itself, and what the user prefers. The same files the bots read and write: the user can read,
 * correct and remove any of them.
 */

export type ViewScope = "shared" | "bot" | "user";

export interface MemoryView {
  scopes: {
    scope: ViewScope;
    botId?: string;
    title: string;
    about: string;
    files: { path: string; bytes: number }[];
  }[];
}

async function storeFor(ctx: Ctx, chatId: string, scope: ViewScope, botId?: string): Promise<{ id: string; target: { store: "you" | "team" | "bot"; chatId: string; botId?: string } }> {
  const chat = (await getChat(ctx.db, chatId))?.chat;
  if (!chat) notFound("no such chat");
  if (scope === "user") return { id: (await ensureStore(ctx.brain, "you")).id, target: { store: "you", chatId } };
  if (scope === "shared") {
    if (chat.botIds.length < 2) bad("a chat with one bot has no shared memory: its bot keeps its own");
    return { id: (await ensureStore(ctx.brain, "team", chatId)).id, target: { store: "team", chatId } };
  }
  if (scope !== "bot" || !botId || !chat.botIds.includes(botId)) bad("that bot isn't on this team");
  return { id: (await ensureStore(ctx.brain, "bot", botId)).id, target: { store: "bot", chatId, botId } };
}

export async function memoryView(ctx: Ctx, chatId: string): Promise<MemoryView> {
  const chat = (await getChat(ctx.db, chatId))?.chat;
  if (!chat) notFound("no such chat");
  const files = async (storeId: string) => (await listFiles(ctx.brain, storeId, "/")).filter((f) => !f.path.startsWith("/skill-drafts/")).map((f) => ({ path: f.path, bytes: Buffer.byteLength(f.content) }));
  const scopes: MemoryView["scopes"] = [];
  if (chat.botIds.length > 1) {
    scopes.push({ scope: "shared", title: "Shared by the team", about: "The team's working agreement, plan, findings and decisions. Every bot on this team reads and writes it.", files: await files((await ensureStore(ctx.brain, "team", chatId)).id) });
  }
  for (const id of chat.botIds) {
    const bot = (await getBot(ctx.db, id))?.bot;
    if (!bot) continue;
    scopes.push({ scope: "bot", botId: id, title: `${bot.name}'s own`, about: `Only ${bot.name} reads and writes this: its notes and lessons about its own job.`, files: await files((await ensureStore(ctx.brain, "bot", id)).id) });
  }
  scopes.push({ scope: "user", title: "About you", about: "What you prefer and are working on. Every bot on every team reads it.", files: await files((await ensureStore(ctx.brain, "you")).id) });
  return { scopes };
}

export async function readMemoryFile(ctx: Ctx, chatId: string, scope: ViewScope, botId: string | undefined, path: string): Promise<{ path: string; content: string }> {
  const { id } = await storeFor(ctx, chatId, scope, botId);
  const file = await readFile(ctx.brain, id, normPath(path));
  if (!file) notFound("no such file");
  return { path: file.path, content: file.content };
}

/** The user writes or corrects a memory file. It applies at once and can be undone in Learning like any other change. */
export async function writeMemoryFile(ctx: Ctx, chatId: string, p: { scope: ViewScope; botId?: string; path: string; content: string }): Promise<{ status: string; reason: string | null }> {
  const { target } = await storeFor(ctx, chatId, p.scope, p.botId);
  if (typeof p.content !== "string" || !p.content.trim()) bad("the file is empty: delete it instead");
  if (Buffer.byteLength(p.content) > MAX_MEMORY_BYTES) bad(`a memory file can be ${MAX_MEMORY_BYTES} bytes at most; split it`);
  const row = await applyOp(ctx, { kind: "memory", ...target, path: normPath(p.path), content: p.content, action: "upsert", reason: "written by you" }, "user");
  if (row.status === "rejected") bad(row.reason ?? "not saved");
  await audit(ctx.db, { actor: "app", action: "memory.write", target: `${row.store}${row.path}` });
  return { status: row.status, reason: row.reason };
}

export async function deleteMemoryFile(ctx: Ctx, chatId: string, scope: ViewScope, botId: string | undefined, path: string): Promise<void> {
  const { target } = await storeFor(ctx, chatId, scope, botId);
  const row = await applyOp(ctx, { kind: "memory", ...target, path: normPath(path), action: "delete", reason: "removed by you" }, "user");
  await audit(ctx.db, { actor: "app", action: "memory.delete", target: `${row.store}${row.path}` });
}
