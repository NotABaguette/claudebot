import type Anthropic from "@anthropic-ai/sdk";
import { bad } from "./http.ts";
import { tagHeaders } from "./meter.ts";
import { ALLOWED_MODELS, FALLBACK_BETA, FALLBACK_MODELS } from "./models.ts";
import { maxOutputCap } from "./modelsettings.ts";

/** Fields the app may send. Everything else is dropped. */
const ALLOWED_FIELDS = [
  "model",
  "max_tokens",
  "system",
  "messages",
  "tools",
  "tool_choice",
  "thinking",
  "output_config",
  "cache_control",
  "metadata",
] as const;

/** The reply limit's floor cap; a tier the owner allowed more (Settings → Models) raises it, up to 128k. */
const MAX_TOKENS_CAP = 64000;

/**
 * Validate and normalize a fast-lane request from the app.
 * - only allow-listed fields and models
 * - always streaming
 * - adds the server-side refusal fallback where the model supports it
 */
export function sanitizeMessageRequest(body: Record<string, unknown>): {
  params: Anthropic.Beta.Messages.MessageCreateParamsStreaming;
  betas: string[];
} {
  if (!body || typeof body !== "object") bad("body must be an object");
  const model = body.model;
  if (typeof model !== "string" || !ALLOWED_MODELS.has(model)) bad(`model not allowed: ${String(model)}`);
  if (!Array.isArray(body.messages) || body.messages.length === 0) bad("messages required");
  const maxTokens = Number(body.max_tokens ?? 8000);
  if (!Number.isFinite(maxTokens) || maxTokens < 1) bad("invalid max_tokens");

  const out: Record<string, unknown> = {};
  for (const k of ALLOWED_FIELDS) if (body[k] !== undefined) out[k] = body[k];
  out.max_tokens = Math.min(Math.floor(maxTokens), Math.max(MAX_TOKENS_CAP, maxOutputCap()));
  out.stream = true;

  const betas: string[] = [];
  const thinking = out.thinking as { block_binding?: unknown } | undefined;
  if (thinking && typeof thinking === "object" && thinking.block_binding !== undefined) betas.push("thinking-binding-controls-2026-08-01");
  if (FALLBACK_MODELS.has(model)) {
    out.fallbacks = "default";
    betas.push(FALLBACK_BETA);
  }
  return { params: out as unknown as Anthropic.Beta.Messages.MessageCreateParamsStreaming, betas };
}

/**
 * Stream a Messages API response straight back to the app as SSE.
 * The SDK makes the request (auth, version header, retries before the stream opens);
 * we hand its raw byte stream to the client untouched, so the app sees the standard event format.
 */
export async function proxyMessages(client: Anthropic, body: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
  const { params, betas } = sanitizeMessageRequest(body);
  const upstream = await client.beta.messages
    .create({ ...params, ...(betas.length ? { betas: betas as Anthropic.Beta.AnthropicBeta[] } : {}) }, { signal, headers: tagHeaders({ source: "chat" }) })
    .asResponse();
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": upstream.headers.get("content-type") ?? "text/event-stream",
      "cache-control": "no-cache",
      "x-request-id": upstream.headers.get("request-id") ?? "",
    },
  });
}
