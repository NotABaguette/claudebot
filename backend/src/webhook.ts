import type Anthropic from "@anthropic-ai/sdk";
import { pushAll } from "./apns";
import { addFeed } from "./db";
import type { Env } from "./env";
import { HttpError, nowIso } from "./http";
import { ingestCloudLearning, runRetro } from "./learning";
import { FeedItem, listRunEvents, normalizeEvent, registerRoutineSession, runPrimaryBotName, sessionSetup } from "./managed";

interface Ctx {
  client: Anthropic;
  db: D1Database;
  env: Env;
}

/**
 * Anthropic -> us. Payloads are thin (type + ids): verify, then fetch what changed.
 * Returns quickly; slow follow-up work (learning, the Coach) goes to waitUntil.
 */
export async function handleWebhook(ctx: Ctx, req: Request, waitUntil: (p: Promise<unknown>) => void): Promise<Response> {
  const body = await req.text();
  const headers: Record<string, string> = {};
  req.headers.forEach((v, k) => (headers[k] = v));
  let event: Anthropic.Beta.Webhooks.BetaWebhookEvent;
  try {
    event = ctx.client.beta.webhooks.unwrap(body, { headers, key: ctx.env.ANTHROPIC_WEBHOOK_SIGNING_KEY });
  } catch {
    throw new HttpError(401, "bad webhook signature");
  }
  // idempotency: deliveries can repeat
  const seen = await ctx.db.prepare("SELECT 1 AS x FROM kv WHERE key = ?").bind(`whk:${event.id}`).first();
  if (seen) return new Response("ok");
  await ctx.db.prepare("INSERT OR IGNORE INTO kv (key, value) VALUES (?, ?)").bind(`whk:${event.id}`, nowIso()).run();

  const data = event.data as { type: string; id: string };
  switch (data.type) {
    case "deployment_run.started":
    case "deployment_run.succeeded":
      await registerRoutineSession(ctx, data.id);
      break;
    case "deployment_run.failed":
      await pushAll(ctx.env, ctx.db, { title: "A routine failed to start", body: "Open Forge to see details." });
      break;
    case "session.status_idled":
    case "session.requires_action":
    case "session.budget_reached":
    case "session.status_terminated":
      await onSessionSettled(ctx, data.id, data.type, waitUntil);
      break;
    default:
      break;
  }
  return new Response("ok");
}

export async function onSessionSettled(ctx: Ctx, sessionId: string, type: string, waitUntil: (p: Promise<unknown>) => void): Promise<void> {
  const run = await ctx.db.prepare("SELECT * FROM runs WHERE id = ?").bind(sessionId).first<{ id: string; chat_id: string; bot_id: string | null; solo_bot_id: string | null; status: string }>();
  if (!run) return; // not ours (or a routine whose run webhook hasn't arrived; it will be picked up on the next idle)
  const info = await runPrimaryBotName(ctx, sessionId);
  const events = await listRunEvents(ctx, sessionId, info.ingestedUntil);
  const items: FeedItem[] = [];
  for (const e of events) {
    const item = normalizeEvent(e, info.botName);
    if (!item || item.kind === "activity") continue;
    items.push(item);
    await addFeed(ctx.db, run.chat_id, item.kind === "approval" ? "approval" : item.kind, { runId: sessionId, ...item });
  }
  const last = events.at(-1);
  const lastStatus = [...items].reverse().find((i) => i.kind === "status")?.status;
  const status =
    type === "session.status_terminated" ? "failed" : type === "session.budget_reached" ? "budget" : type === "session.requires_action" ? "waiting" : lastStatus ?? "done";
  await ctx.db
    .prepare("UPDATE runs SET status = ?, ingested_until = COALESCE(?, ingested_until), finished_at = CASE WHEN ? IN ('done','failed','budget') THEN ? ELSE finished_at END WHERE id = ?")
    .bind(status, last ? String(last.id) : null, status, nowIso(), sessionId)
    .run();

  const lastMessage = [...items].reverse().find((i) => i.kind === "message");
  const title =
    status === "waiting" ? `${info.botName} needs your approval` : status === "budget" ? `${info.botName} hit the run budget` : status === "failed" ? `${info.botName}'s run failed` : `${info.botName} finished`;
  await pushAll(ctx.env, ctx.db, { title, body: lastMessage?.text ?? "Open Forge to see the result.", chatId: run.chat_id, runId: sessionId });

  if (status === "done" || status === "budget") {
    // learning happens after we answer the webhook
    waitUntil(
      (async () => {
        try {
          const setup = await sessionSetup(ctx, run.chat_id, run.solo_bot_id ?? undefined).catch(() => null);
          if (setup) {
            await ingestCloudLearning(ctx, { chatId: run.chat_id, since: info.createdAt, storeNames: setup.storeNames, botIds: setup.botIds });
          }
          const transcript = events
            .map((e) => normalizeEvent(e, info.botName))
            .filter((i): i is FeedItem => !!i && (i.kind === "message" || i.kind === "handoff"))
            .map((i) => (i.kind === "handoff" ? `[${i.bot} -> ${i.to}]: ${i.text}` : `[${i.bot}]: ${i.text}`))
            .join("\n\n");
          if (transcript) await runRetro(ctx, { chatId: run.chat_id, transcript, signals: `cloud run ended with status ${status}` });
        } catch (e) {
          console.error("post-run learning failed", e);
        }
      })(),
    );
  }
}
