/**
 * Anthropic Messages API <-> OpenAI Chat Completions, so any OpenAI-compatible endpoint (OpenAI, OpenRouter,
 * Groq, Together, DeepSeek, Mistral, vLLM, Ollama, LM Studio, ...) can stand in for Claude everywhere in Forge:
 * the app's chat, the server's own calls (Loop Master, Coach, reviews) and Claude Code on the team machines.
 *
 * What translates: system prompts, text, images, tool definitions/calls/results, tool_choice, stop sequences,
 * JSON-schema output, streaming (as Anthropic SSE events) and token usage. Images in tool results only for the
 * tiers in MODEL_VISION_TIERS (moved into a user message); otherwise they become "[image]".
 * What doesn't: thinking blocks, prompt caching, PDFs, and Anthropic's server tools (web search/fetch) are
 * dropped, since Chat Completions has no equivalent. A model's own thinking (reasoning_content, <think> spans)
 * is left out of the reply.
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

/** A tool result as text. Its images are left as a marker, or, with `hoisted`, collected there to send after it. */
function toolResultText(content: unknown, hoisted?: J[]): string {
  if (typeof content === "string") return content;
  return blocks(content)
    .map((b) => {
      if (b.type === "text") return text(b.text);
      if (b.type !== "image") return "";
      const p = hoisted && imagePart(b);
      if (!p) return "[image]";
      hoisted.push(p);
      return "[image: in the next message]";
    })
    .filter(Boolean)
    .join("\n");
}

function imagePart(b: Block): J | null {
  const src = (b.source ?? {}) as J;
  if (src.type === "base64") return { type: "image_url", image_url: { url: `data:${text(src.media_type)};base64,${text(src.data)}` } };
  if (src.type === "url") return { type: "image_url", image_url: { url: text(src.url) } };
  return null;
}

/** What a model without structured output is told instead. */
export function schemaNote(schema: unknown): string {
  return `Reply with only a JSON object matching this JSON Schema, no prose and no code fences:\n${JSON.stringify(schema)}`;
}

export interface ChatRequestOptions {
  maxTokensField?: "max_tokens" | "max_completion_tokens";
  /**
   * Tool results can't carry images in Chat Completions. For a model that reads images, they are sent in a user
   * message right after the tool results instead (MODEL_VISION_TIERS); otherwise they become "[image]".
   */
  hoistToolImages?: boolean;
}

/** Anthropic request body -> Chat Completions request body. */
export function toChatRequest(body: J, model: string, opts: ChatRequestOptions = {}): J {
  const out: J[] = [];
  let system = systemText(body.system);
  const format = ((body.output_config as J | undefined)?.format ?? null) as J | null;
  if (format?.type === "json_schema") {
    // providers without structured outputs still get told what to return
    system = `${system}\n\n${schemaNote(format.schema)}`.trim();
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
    const hoisted: J[] | undefined = opts.hoistToolImages ? [] : undefined;
    for (const b of bs.filter((x) => x.type === "tool_result")) {
      const t = toolResultText(b.content, hoisted);
      out.push({ role: "tool", tool_call_id: text(b.tool_use_id), content: b.is_error ? `Error: ${t}` : t || "(empty)" });
    }
    const parts: J[] = hoisted?.length ? [{ type: "text", text: "Images from the tool results above:" }, ...hoisted] : [];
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
    // strict: a server with constrained decoding keeps the arguments to the schema (relaxedChatRequest drops it)
    req.tools = tools.map((t) => ({ type: "function", function: { name: text(t.name), description: text(t.description), parameters: t.input_schema, strict: true } }));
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

/** Whether a Chat Completions request asks for something a plainer server may refuse (structured output, strict tools). */
export function hasStrictParts(req: J): boolean {
  return Boolean(req.response_format) || ((req.tools ?? []) as J[]).some((t) => (t.function as J | undefined)?.strict);
}

/** The same request without structured output and strict tools, for a server that refused them. */
export function relaxedChatRequest(req: J): J {
  const { response_format: _, ...plain } = req;
  if (Array.isArray(plain.tools)) {
    plain.tools = (plain.tools as J[]).map((t) => {
      const { strict: _s, ...f } = (t.function ?? {}) as J;
      return { ...t, function: f };
    });
  }
  return plain;
}

// ---------- thinking in the text ----------

const THINK_OPEN = "<think>";
const THINK_CLOSE = "</think>";

/** How much of the end of `s` could be the start of `tag` (a tag split across stream chunks). */
function partialTagAt(s: string, tag: string): number {
  const low = s.toLowerCase();
  for (let n = Math.min(tag.length - 1, s.length); n > 0; n--) if (tag.startsWith(low.slice(s.length - n))) return n;
  return 0;
}

/**
 * Takes <think>...</think> spans out of a model's text, also when a tag is split across stream chunks. Reasoning
 * models on servers without a reasoning parser put their thinking there; callers want the answer only.
 */
export class ThinkStripper {
  private inside = false;
  private carry = "";
  private started = false;

  push(s: string): string {
    let buf = this.carry + s;
    this.carry = "";
    let out = "";
    while (buf) {
      const tag = this.inside ? THINK_CLOSE : THINK_OPEN;
      const at = buf.toLowerCase().indexOf(tag);
      if (at >= 0) {
        if (!this.inside) out += buf.slice(0, at);
        buf = buf.slice(at + tag.length);
        this.inside = !this.inside;
        continue;
      }
      const keep = partialTagAt(buf, tag);
      if (!this.inside) out += buf.slice(0, buf.length - keep);
      this.carry = buf.slice(buf.length - keep);
      break;
    }
    return this.lead(out);
  }

  /** What was held back as a possible tag and wasn't one. */
  flush(): string {
    const rest = this.inside ? "" : this.carry;
    this.carry = "";
    return this.lead(rest);
  }

  // the blank lines a model leaves after its thinking would otherwise open the reply
  private lead(out: string): string {
    if (this.started) return out;
    const t = out.replace(/^\s+/, "");
    if (t) this.started = true;
    return t;
  }
}

export function stripThinking(s: string): string {
  const t = new ThinkStripper();
  return t.push(s) + t.flush();
}

// ---------- token estimates ----------

/** What an image costs, roughly, on most vision models (a ~1000px picture). */
export const IMAGE_TOKENS = 1600;

const ARABIC_SCRIPT = (c: number) => (c >= 0x0600 && c <= 0x06ff) || (c >= 0x0750 && c <= 0x077f) || (c >= 0x0870 && c <= 0x08ff) || (c >= 0xfb50 && c <= 0xfdff) || (c >= 0xfe70 && c <= 0xfeff);
const DENSE_SCRIPT = (c: number) => (c >= 0x3000 && c <= 0x9fff) || (c >= 0xac00 && c <= 0xd7af) || (c >= 0xf900 && c <= 0xfaff) || c >= 0x20000;

/**
 * Tokens in a text, by script: tokenizers give English and code about 4 characters a token, but Persian and
 * Arabic only 1.5-2.5 and Chinese, Japanese and Korean about one. Errs high: the count sizes a context window.
 */
export function scriptTokens(s: string): number {
  let t = 0;
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0;
    t += c < 0x80 ? 0.25 : ARABIC_SCRIPT(c) ? 0.7 : DENSE_SCRIPT(c) ? 1 : 0.5;
  }
  return Math.ceil(t);
}

/** Input tokens of an Anthropic request (system, messages, tools), when the provider can't count them. */
export function estimateTokens(body: J): number {
  let images = 0;
  const json = JSON.stringify({ system: body.system ?? "", messages: body.messages ?? [], tools: body.tools ?? [] }, (_k, v: unknown) => {
    const b = v as Block | null;
    if (b && typeof b === "object" && (b.type === "image" || b.type === "document") && b.source) {
      images++;
      return { type: b.type };
    }
    return v;
  });
  return scriptTokens(json) + images * IMAGE_TOKENS;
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

/**
 * The input that stands for tool arguments that aren't a JSON object. Claude Code (the pinned version) answers it
 * with "InputValidationError: JSON parse failed ... You sent: <raw>" without running the tool; the chat lane
 * checks for it (unparsedToolInput). An empty object instead would run the tool with no arguments at all.
 */
export const UNPARSED_INPUT = "__unparsedToolInput";

function unparsedArgs(raw: string): J {
  return { [UNPARSED_INPUT]: { raw: raw.slice(0, 2048), len: raw.length } };
}

/** The raw arguments behind a stand-in input, or null for a real one. */
export function unparsedToolInput(input: unknown): { raw: string; len: number } | null {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  const v = (input as J)[UNPARSED_INPUT] as { raw?: unknown; len?: unknown } | undefined;
  return v && typeof v.raw === "string" ? { raw: v.raw, len: Number(v.len ?? v.raw.length) } : null;
}

function parseArgs(s: unknown): J {
  const raw = text(s);
  if (!raw.trim()) return {}; // a tool without arguments
  try {
    const v = JSON.parse(raw) as unknown;
    if (v && typeof v === "object" && !Array.isArray(v)) return v as J;
  } catch {
    // below
  }
  return unparsedArgs(raw);
}

/** Streamed arguments as one input_json_delta: the text itself when it is a JSON object, else the stand-in. */
function argsJson(raw: string): string {
  const v = parseArgs(raw);
  return unparsedToolInput(v) ? JSON.stringify(v) : raw;
}

let counter = 0;
const msgId = () => `msg_gw${Date.now().toString(36)}${(counter++).toString(36)}`;

/** Chat Completions response -> Anthropic message. `model` is the model name the caller asked for. */
export function fromChatResponse(res: J, model: string): J {
  const choice = ((res.choices ?? []) as J[])[0] ?? {};
  const msg = (choice.message ?? {}) as J;
  const content: J[] = [];
  // reasoning_content (a reasoning parser's output) is left out, as is thinking inline in the text
  const answer = stripThinking(text(msg.content));
  if (answer) content.push({ type: "text", text: answer });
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
  // a tool's arguments are sent whole when its block ends, once it's known whether they parse (argsJson)
  const toolArgs = new Map<number, string>(); // our block index -> arguments so far
  const think = new ThinkStripper();
  let stop = "end_turn";
  let usage = { input_tokens: 0, output_tokens: 0 };
  let finished = false;

  return new ReadableStream<Uint8Array>({
    async start(controller) {
      const closeOpen = () => {
        if (open === "tool") {
          const raw = toolArgs.get(index) ?? "";
          if (raw.trim()) controller.enqueue(event("content_block_delta", { index, delta: { type: "input_json_delta", partial_json: argsJson(raw) } }));
        }
        if (open) controller.enqueue(event("content_block_stop", { index }));
        open = null;
      };
      const say = (t: string) => {
        if (!t) return;
        if (open !== "text") {
          closeOpen();
          index++;
          open = "text";
          controller.enqueue(event("content_block_start", { index, content_block: { type: "text", text: "" } }));
        }
        controller.enqueue(event("content_block_delta", { index, delta: { type: "text_delta", text: t } }));
      };
      const finish = () => {
        if (finished) return;
        finished = true;
        say(think.flush());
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
        // delta.reasoning_content / delta.reasoning (a server's reasoning parser) are thinking: not passed on
        say(think.push(text(delta.content)));
        for (const tc of (delta.tool_calls ?? []) as J[]) {
          const i = Number(tc.index ?? 0);
          const f = (tc.function ?? {}) as J;
          if (!toolBlocks.has(i)) {
            say(think.flush());
            closeOpen();
            index++;
            open = "tool";
            toolBlocks.set(i, index);
            controller.enqueue(event("content_block_start", { index, content_block: { type: "tool_use", id: text(tc.id) || `toolu_${msgId()}`, name: text(f.name), input: {} } }));
          }
          const b = toolBlocks.get(i)!;
          if (text(f.arguments)) toolArgs.set(b, (toolArgs.get(b) ?? "") + text(f.arguments));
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
