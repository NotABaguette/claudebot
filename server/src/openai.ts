/**
 * Anthropic Messages API <-> OpenAI Chat Completions, so any OpenAI-compatible endpoint (OpenAI, OpenRouter,
 * Groq, Together, DeepSeek, Mistral, vLLM, Ollama, LM Studio, ...) can stand in for Claude everywhere in Forge:
 * the app's chat, the server's own calls (Loop Master, Coach, reviews) and Claude Code on the team machines.
 *
 * What translates: system prompts, text, images, tool definitions/calls/results, tool_choice, stop sequences,
 * JSON-schema output, streaming (as Anthropic SSE events) and token usage.
 * What doesn't: thinking blocks, prompt caching, PDFs, and Anthropic's server tools (web search/fetch) are
 * dropped, since Chat Completions has no equivalent.
 */

type J = Record<string, unknown>;
type Block = J & { type?: string };

const text = (v: unknown) => (typeof v === "string" ? v : "");

function systemText(system: unknown): string {
  if (typeof system === "string") return system;
  if (Array.isArray(system)) return system.map((b) => text((b as Block).text)).filter(Boolean).join("\n\n");
  return "";
}

function blocks(content: unknown): Block[] {
  if (typeof content === "string") return [{ type: "text", text: content }];
  return Array.isArray(content) ? (content as Block[]) : [];
}

function toolResultText(content: unknown): string {
  if (typeof content === "string") return content;
  return blocks(content)
    .map((b) => (b.type === "text" ? text(b.text) : b.type === "image" ? "[image]" : ""))
    .filter(Boolean)
    .join("\n");
}

function imagePart(b: Block): J | null {
  const src = (b.source ?? {}) as J;
  if (src.type === "base64") return { type: "image_url", image_url: { url: `data:${text(src.media_type)};base64,${text(src.data)}` } };
  if (src.type === "url") return { type: "image_url", image_url: { url: text(src.url) } };
  return null;
}

/** Anthropic request body -> Chat Completions request body. */
export function toChatRequest(body: J, model: string, opts: { maxTokensField?: "max_tokens" | "max_completion_tokens" } = {}): J {
  const out: J[] = [];
  let system = systemText(body.system);
  const format = ((body.output_config as J | undefined)?.format ?? null) as J | null;
  if (format?.type === "json_schema") {
    // providers without structured outputs still get told what to return
    system = `${system}\n\nReply with only a JSON object matching this JSON Schema, no prose and no code fences:\n${JSON.stringify(format.schema)}`.trim();
  }
  if (system) out.push({ role: "system", content: system });

  for (const m of (body.messages ?? []) as J[]) {
    const bs = blocks(m.content);
    if (m.role === "assistant") {
      const content = bs.filter((b) => b.type === "text").map((b) => text(b.text)).join("");
      const calls = bs
        .filter((b) => b.type === "tool_use")
        .map((b) => ({ id: text(b.id), type: "function", function: { name: text(b.name), arguments: JSON.stringify(b.input ?? {}) } }));
      if (!content && !calls.length) continue;
      out.push({ role: "assistant", content: content || null, ...(calls.length ? { tool_calls: calls } : {}) });
      continue;
    }
    // user turn: tool results become "tool" messages (they must directly follow the assistant's tool calls)
    for (const b of bs.filter((x) => x.type === "tool_result")) {
      const t = toolResultText(b.content);
      out.push({ role: "tool", tool_call_id: text(b.tool_use_id), content: b.is_error ? `Error: ${t}` : t || "(empty)" });
    }
    const parts: J[] = [];
    for (const b of bs) {
      if (b.type === "text" && text(b.text)) parts.push({ type: "text", text: text(b.text) });
      else if (b.type === "image") {
        const p = imagePart(b);
        if (p) parts.push(p);
      } else if (b.type === "document") parts.push({ type: "text", text: "[A PDF was attached, but this model provider can't read PDFs.]" });
    }
    if (parts.length) out.push({ role: "user", content: parts.length === 1 && parts[0].type === "text" ? parts[0].text : parts });
  }

  const req: J = { model, messages: out };
  const maxTokens = Number(body.max_tokens ?? 4096);
  req[opts.maxTokensField ?? "max_tokens"] = maxTokens;
  if (typeof body.temperature === "number") req.temperature = body.temperature;
  if (typeof body.top_p === "number") req.top_p = body.top_p;
  if (Array.isArray(body.stop_sequences) && body.stop_sequences.length) req.stop = body.stop_sequences.slice(0, 4);

  // only client tools translate; server tools (web_search_*, code_execution_*, ...) have no equivalent
  const tools = ((body.tools ?? []) as J[]).filter((t) => t.input_schema && (!t.type || t.type === "custom"));
  if (tools.length) {
    req.tools = tools.map((t) => ({ type: "function", function: { name: text(t.name), description: text(t.description), parameters: t.input_schema } }));
    const tc = (body.tool_choice ?? null) as J | null;
    if (tc?.type === "any") req.tool_choice = "required";
    else if (tc?.type === "none") req.tool_choice = "none";
    else if (tc?.type === "tool") req.tool_choice = { type: "function", function: { name: text(tc.name) } };
    if (tc?.disable_parallel_tool_use) req.parallel_tool_calls = false;
  }
  if (format?.type === "json_schema") req.response_format = { type: "json_schema", json_schema: { name: "output", schema: format.schema, strict: true } };
  if (body.stream) {
    req.stream = true;
    req.stream_options = { include_usage: true };
  }
  return req;
}

/**
 * The JSON object in a model's answer. Providers without structured output are only told to return JSON, and
 * their models often wrap it: a code fence, a sentence before it, a block of thinking. Callers parse the text as
 * JSON, so the wrapping is taken off here.
 */
export function jsonOnly(s: string): string {
  const t = s.replace(/<think>[\s\S]*?<\/think>/gi, "").trim();
  if (t.startsWith("{") && t.endsWith("}")) return t;
  const fenced = /```(?:json)?\s*([\s\S]*?)```/i.exec(t);
  const inner = (fenced ? fenced[1] : t).trim();
  const a = inner.indexOf("{");
  const b = inner.lastIndexOf("}");
  return a >= 0 && b > a ? inner.slice(a, b + 1) : t;
}

const STOP: Record<string, string> = { stop: "end_turn", length: "max_tokens", tool_calls: "tool_use", function_call: "tool_use", content_filter: "refusal" };

function parseArgs(s: unknown): unknown {
  try {
    return JSON.parse(text(s) || "{}");
  } catch {
    return {};
  }
}

let counter = 0;
const msgId = () => `msg_gw${Date.now().toString(36)}${(counter++).toString(36)}`;

/** Chat Completions response -> Anthropic message. `model` is the model name the caller asked for. */
export function fromChatResponse(res: J, model: string): J {
  const choice = ((res.choices ?? []) as J[])[0] ?? {};
  const msg = (choice.message ?? {}) as J;
  const content: J[] = [];
  if (text(msg.content)) content.push({ type: "text", text: text(msg.content) });
  for (const c of (msg.tool_calls ?? []) as J[]) {
    const f = (c.function ?? {}) as J;
    content.push({ type: "tool_use", id: text(c.id) || `toolu_${msgId()}`, name: text(f.name), input: parseArgs(f.arguments) });
  }
  const usage = (res.usage ?? {}) as J;
  return {
    id: msgId(),
    type: "message",
    role: "assistant",
    model,
    content,
    stop_reason: msg.refusal ? "refusal" : (STOP[text(choice.finish_reason)] ?? "end_turn"),
    stop_sequence: null,
    usage: { input_tokens: Number(usage.prompt_tokens ?? 0), output_tokens: Number(usage.completion_tokens ?? 0) },
  };
}

/** A Chat Completions SSE stream -> an Anthropic Messages SSE stream. */
export function fromChatStream(upstream: ReadableStream<Uint8Array>, model: string): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  const dec = new TextDecoder();
  const event = (name: string, data: J) => enc.encode(`event: ${name}\ndata: ${JSON.stringify({ type: name, ...data })}\n\n`);
  let buf = "";
  let index = -1;
  let open: "text" | "tool" | null = null;
  const toolBlocks = new Map<number, number>(); // openai tool_call index -> our block index
  let stop = "end_turn";
  let usage = { input_tokens: 0, output_tokens: 0 };
  let finished = false;

  return new ReadableStream<Uint8Array>({
    async start(controller) {
      const closeOpen = () => {
        if (open) controller.enqueue(event("content_block_stop", { index }));
        open = null;
      };
      const finish = () => {
        if (finished) return;
        finished = true;
        closeOpen();
        controller.enqueue(event("message_delta", { delta: { stop_reason: stop, stop_sequence: null }, usage: { output_tokens: usage.output_tokens, input_tokens: usage.input_tokens } }));
        controller.enqueue(event("message_stop", {}));
      };
      controller.enqueue(event("message_start", { message: { id: msgId(), type: "message", role: "assistant", model, content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 0, output_tokens: 0 } } }));
      const handle = (data: string) => {
        if (data === "[DONE]") return finish();
        let chunk: J;
        try {
          chunk = JSON.parse(data);
        } catch {
          return;
        }
        if (chunk.error) {
          const e = chunk.error as J;
          controller.enqueue(event("error", { error: { type: "api_error", message: text(e.message) || "upstream error" } }));
          return;
        }
        const u = chunk.usage as J | undefined;
        if (u) usage = { input_tokens: Number(u.prompt_tokens ?? 0), output_tokens: Number(u.completion_tokens ?? 0) };
        const choice = ((chunk.choices ?? []) as J[])[0];
        if (!choice) return;
        const delta = (choice.delta ?? {}) as J;
        if (text(delta.content)) {
          if (open !== "text") {
            closeOpen();
            index++;
            open = "text";
            controller.enqueue(event("content_block_start", { index, content_block: { type: "text", text: "" } }));
          }
          controller.enqueue(event("content_block_delta", { index, delta: { type: "text_delta", text: text(delta.content) } }));
        }
        for (const tc of (delta.tool_calls ?? []) as J[]) {
          const i = Number(tc.index ?? 0);
          const f = (tc.function ?? {}) as J;
          if (!toolBlocks.has(i)) {
            closeOpen();
            index++;
            open = "tool";
            toolBlocks.set(i, index);
            controller.enqueue(event("content_block_start", { index, content_block: { type: "tool_use", id: text(tc.id) || `toolu_${msgId()}`, name: text(f.name), input: {} } }));
          }
          if (text(f.arguments)) controller.enqueue(event("content_block_delta", { index: toolBlocks.get(i)!, delta: { type: "input_json_delta", partial_json: text(f.arguments) } }));
        }
        if (choice.finish_reason) stop = STOP[text(choice.finish_reason)] ?? "end_turn";
      };
      try {
        const reader = upstream.getReader();
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          let nl: number;
          while ((nl = buf.indexOf("\n")) >= 0) {
            const line = buf.slice(0, nl).replace(/\r$/, "");
            buf = buf.slice(nl + 1);
            if (line.startsWith("data:")) handle(line.slice(5).trim());
          }
        }
        if (buf.startsWith("data:")) handle(buf.slice(5).trim());
        finish();
        controller.close();
      } catch (e) {
        controller.enqueue(event("error", { error: { type: "api_error", message: String((e as Error).message ?? e) } }));
        controller.close();
      }
    },
  });
}

/**
 * An OpenAI-style error body -> an Anthropic-style one, keeping the status. A router's metadata (OpenRouter: the
 * model host's own error and its name) rides along, so modelerrors.ts can say what the host actually said.
 */
export function anthropicError(status: number, body: string): J {
  let message = body.slice(0, 300);
  let metadata: unknown;
  try {
    const j = JSON.parse(body) as J;
    const e = (j.error ?? j) as J;
    message = text(e.message) || text(j.message) || message;
    if (e.metadata && typeof e.metadata === "object") metadata = e.metadata;
  } catch {
    // not JSON
  }
  const type =
    status === 401 ? "authentication_error" : status === 403 ? "permission_error" : status === 404 ? "not_found_error" : status === 429 ? "rate_limit_error" : status >= 500 ? "api_error" : "invalid_request_error";
  return { type: "error", error: { type, message: message.slice(0, 300), ...(metadata ? { metadata } : {}) } };
}
