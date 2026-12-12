import { ensureStore } from "./brain.ts";
import { officeMount } from "./delegate.ts";
import type { Ctx } from "./context.ts";
import { type ChatRecord, getChat } from "./db.ts";
import { notFound } from "./http.ts";
import type { StoreMount, TeamBox } from "./machine.ts";

/** The memory folders a team's machine sees at /mnt/memory (skills read-only). */
export async function teamMounts(ctx: Ctx, chat: ChatRecord): Promise<StoreMount[]> {
  const mounts: StoreMount[] = [];
  const add = async (kind: "you" | "skills" | "team" | "bot", key?: string) => {
    const s = await ensureStore(ctx.brain, kind, key);
    mounts.push({ name: s.name, hostDir: ctx.brain.dir(s.name), readOnly: kind === "skills" });
  };
  await add("you");
  await add("skills");
  if (chat.botIds.length > 1) await add("team", chat.id);
  for (const id of chat.botIds) await add("bot", id);
  // the team's folder in the shared office folder, once it has delegated office work (delegate.ts)
  const office = officeMount(ctx, chat.id);
  if (office) mounts.push(office);
  return mounts;
}

export async function teamBox(ctx: Ctx, chatId: string): Promise<{ box: TeamBox; mounts: StoreMount[]; chat: ChatRecord }> {
  const found = await getChat(ctx.db, chatId);
  if (!found) notFound("chat not synced; open it in the app once");
  const mounts = await teamMounts(ctx, found.chat);
  const box = await ctx.runtime.ensureTeam(chatId, mounts);
  return { box, mounts, chat: found.chat };
}
