import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { HttpError } from "./http.ts";
import { type ConnectionView, addConnection, getConnection, reconnect, updateConnection } from "./mcphub.ts";
import { type NextcloudView, deleteNextcloud, deskMcpUrl, newDeskToken, nextcloudView, saveNextcloud } from "./officedesk.ts";
import { forgetSecretValues } from "./secrets.ts";

/**
 * Settings -> Office: the Nextcloud account and the "office" connection that gives teams the Desk's Office
 * tools. The connection is an ordinary bearer connection (mcphub.ts), so each team and bot gets it like any
 * other: per-tool Allow / Ask / Off, read tools allowed by default, every tool that changes a file asks first.
 */

export const OFFICE_CONNECTION = "office";

export interface OfficeStatus {
  deskUrl: string | null;
  nextcloud: NextcloudView | null;
  connection: ConnectionView | null;
}

async function officeConnectionId(ctx: Ctx): Promise<string | null> {
  const r = await ctx.db.prepare("SELECT id FROM connections WHERE name = ?").bind(OFFICE_CONNECTION).first<{ id: string }>();
  return r?.id ?? null;
}

export async function officeStatus(ctx: Ctx): Promise<OfficeStatus> {
  const id = await officeConnectionId(ctx);
  return { deskUrl: deskMcpUrl(ctx.env), nextcloud: nextcloudView(ctx.env), connection: id ? await getConnection(ctx, id) : null };
}

export async function setNextcloud(ctx: Ctx, input: { url?: string; user?: string; appPassword?: string; root?: string }): Promise<OfficeStatus> {
  const v = saveNextcloud(ctx.env, input);
  forgetSecretValues(ctx.env);
  const id = await officeConnectionId(ctx);
  if (id) reconnect(id); // chat clients reconnect with the new account
  await audit(ctx.db, { actor: "app", action: "office.nextcloud", target: new URL(v.url).host, detail: { user: v.user, root: v.root, password: input.appPassword ? "(replaced)" : "(kept)" } });
  return officeStatus(ctx);
}

export async function clearNextcloud(ctx: Ctx): Promise<OfficeStatus> {
  const had = deleteNextcloud(ctx.env);
  forgetSecretValues(ctx.env);
  const id = await officeConnectionId(ctx);
  if (id) reconnect(id);
  if (had) await audit(ctx.db, { actor: "app", action: "office.nextcloud.remove", target: "nextcloud" });
  return officeStatus(ctx);
}

/**
 * Add (or re-key) the "office" connection to the Desk's MCP endpoint. A fresh token every time: it is sealed
 * as the connection's key, and the Desk gets only its SHA-256. chatId/botIds limit it like any connection.
 */
export async function connectOffice(ctx: Ctx, input: { chatId?: string | null; botIds?: string[] | null }): Promise<OfficeStatus> {
  const url = deskMcpUrl(ctx.env);
  if (!url) throw new HttpError(409, "Office is not set up on this server: set FORGE_DESK_URL to the Desk service (e.g. http://desk-api:8790)");
  const token = newDeskToken(ctx.env);
  const id = await officeConnectionId(ctx);
  if (id) {
    await updateConnection(ctx, id, { token, ...(input.chatId !== undefined ? { chatId: input.chatId } : {}), ...(input.botIds !== undefined ? { botIds: input.botIds } : {}) });
  } else {
    await addConnection(ctx, { name: OFFICE_CONNECTION, url, auth: "bearer", token, chatId: input.chatId ?? null, botIds: input.botIds ?? null }, "office");
  }
  await audit(ctx.db, { actor: "app", action: "office.connect", target: OFFICE_CONNECTION, detail: { chat: input.chatId ?? "all teams" } });
  return officeStatus(ctx);
}
