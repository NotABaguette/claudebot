import Anthropic from "@anthropic-ai/sdk";
import { type IncomingMessage, type ServerResponse, createServer } from "node:http";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RunTokens, forwardModelCall } from "../src/runproxy.ts";
import { makeHarness } from "./helpers.ts";
import { HARNESS_MIN_COMPACT_WINDOW, agentEnv, harnessLimits, harnessWindowEnv } from "../src/agents.ts";
import type { Env } from "../src/env.ts";
import { SESSION_HEADER, callProvider, checkProviderUrl, configuredWindow, countTokens, forgetModelLists, gatewayFetch, listedWindow, mapModel, providerOf, visionTiers } from "../src/gateway.ts";
import { MODES } from "../src/models.ts";
import { IMAGE_TOKENS, ThinkStripper, anthropicError, estimateTokens, fromChatResponse, fromChatStream, jsonOnly, toChatRequest, unparsedToolInput } from "../src/openai.ts";

type Seen = { method: string; url: string; headers: IncomingMessage["headers"]; body: string };

const servers: { close(): void }[] = [];
afterEach(() => {
  for (const s of servers.splice(0)) s.close();
});

async function upstream(handler: (seen: Seen, res: ServerResponse) => void): Promise<{ url: string; seen: Seen[] }> {
  const seen: Seen[] = [];
  const srv = createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const s = { method: req.method ?? "", url: req.url ?? "", headers: req.headers, body };
      seen.push(s);
      handler(s, res);
    });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  servers.push(srv);
  return { url: `http://127.0.0.1:${(srv.address() as { port: number }).port}`, seen };
}

const env = (e: Partial<Env>): Env => ({ ANTHROPIC_API_KEY: "key-123", ANTHROPIC_BASE_URL: "https://api.anthropic.com", ...e }) as Env;

async function readAll(s: ReadableStream<Uint8Array>): Promise<string> {
  return await new Response(s).text();
}
function sseEvents(raw: string): Record<string, unknown>[] {
  return raw
    .split("\n")
    .filter((l) => l.startsWith("data: "))
    .map((l) => JSON.parse(l.slice(6)));
}

describe("OpenAI translation", () => {
  it("turns an Anthropic request into Chat Completions", () => {
    const req = toChatRequest(
      {
        model: "x",
        system: [{ type: "text", text: "Be brief." }],
        max_tokens: 100,
        temperature: 0.2,
        stop_sequences: ["END"],
        messages: [
          { role: "user", content: [{ type: "text", text: "look" }, { type: "image", source: { type: "base64", media_type: "image/png", data: "AAAA" } }] },
          { role: "assistant", content: [{ type: "thinking", thinking: "hm" }, { type: "text", text: "Checking." }, { type: "tool_use", id: "t1", name: "read", input: { path: "a" } }] },
          { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "file body" }, { type: "text", text: "and?" }] },
        ],
        tools: [{ name: "read", description: "Read a file", input_schema: { type: "object" } }, { type: "web_search_20260318", name: "web_search" }],
        tool_choice: { type: "any" },
        stream: true,
      },
      "gpt-x",
      { maxTokensField: "max_completion_tokens" },
    );
    expect(req.model).toBe("gpt-x");
    expect(req.max_completion_tokens).toBe(100);
    expect(req.temperature).toBe(0.2);
    expect(req.stop).toEqual(["END"]);
    expect(req.messages).toEqual([
      { role: "system", content: "Be brief." },
      { role: "user", content: [{ type: "text", text: "look" }, { type: "image_url", image_url: { url: "data:image/png;base64,AAAA" } }] },
      { role: "assistant", content: "Checking.", tool_calls: [{ id: "t1", type: "function", function: { name: "read", arguments: '{"path":"a"}' } }] },
      { role: "tool", tool_call_id: "t1", content: "file body" },
      { role: "user", content: "and?" },
    ]);
    expect(req.tools).toEqual([{ type: "function", function: { name: "read", description: "Read a file", parameters: { type: "object" }, strict: true } }]);
    expect(req.tool_choice).toBe("required");
    expect(req.stream_options).toEqual({ include_usage: true });
  });

  it("asks for JSON when the caller wants structured output", () => {
    const schema = { type: "object", properties: { ok: { type: "boolean" } } };
    const req = toChatRequest({ messages: [{ role: "user", content: "hi" }], output_config: { format: { type: "json_schema", schema } } }, "m");
    expect(req.response_format).toEqual({ type: "json_schema", json_schema: { name: "output", schema, strict: true } });
    expect((req.messages as { content: string }[])[0].content).toContain('"ok"');
  });

  it("turns a Chat Completions reply into an Anthropic message", () => {
    const m = fromChatResponse(
      { choices: [{ finish_reason: "tool_calls", message: { content: "Sure.", tool_calls: [{ id: "c1", function: { name: "run", arguments: '{"cmd":"ls"}' } }] } }], usage: { prompt_tokens: 12, completion_tokens: 5 } },
      "claude-asked",
    );
    expect(m.model).toBe("claude-asked");
    expect(m.content).toEqual([{ type: "text", text: "Sure." }, { type: "tool_use", id: "c1", name: "run", input: { cmd: "ls" } }]);
    expect(m.stop_reason).toBe("tool_use");
    expect(m.usage).toEqual({ input_tokens: 12, output_tokens: 5 });
    expect(fromChatResponse({ choices: [{ finish_reason: "length", message: { content: "…" } }] }, "m").stop_reason).toBe("max_tokens");
  });

  it("turns a Chat Completions stream into Anthropic stream events", async () => {
    const chunks = [
      { choices: [{ delta: { content: "Hel" } }] },
      { choices: [{ delta: { content: "lo" } }] },
      { choices: [{ delta: { tool_calls: [{ index: 0, id: "c1", function: { name: "run", arguments: '{"cmd":' } }] } }] },
      { choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: '"ls"}' } }] }, finish_reason: "tool_calls" }] },
      { choices: [], usage: { prompt_tokens: 7, completion_tokens: 3 } },
    ];
    const raw = chunks.map((c) => `data: ${JSON.stringify(c)}\n\n`).join("") + "data: [DONE]\n\n";
    // split in awkward places to prove line buffering
    const bytes = new TextEncoder().encode(raw);
    const src = new ReadableStream<Uint8Array>({
      start(c) {
        for (let i = 0; i < bytes.length; i += 17) c.enqueue(bytes.slice(i, i + 17));
        c.close();
      },
    });
    const events = sseEvents(await readAll(fromChatStream(src, "claude-asked")));
    expect(events.map((e) => e.type)).toEqual([
      "message_start",
      "content_block_start",
      "content_block_delta",
      "content_block_delta",
      "content_block_stop",
      "content_block_start",
      "content_block_delta", // a tool's arguments arrive whole, once they're known to parse
      "content_block_stop",
      "message_delta",
      "message_stop",
    ]);
    expect(events[5]).toMatchObject({ index: 1, content_block: { type: "tool_use", id: "c1", name: "run" } });
    expect(events[6]).toMatchObject({ index: 1, delta: { type: "input_json_delta", partial_json: '{"cmd":"ls"}' } });
    expect(events[8]).toMatchObject({ delta: { stop_reason: "tool_use" }, usage: { output_tokens: 3, input_tokens: 7 } });
  });

  it("maps provider errors to Anthropic error types", () => {
    expect(anthropicError(429, JSON.stringify({ error: { message: "slow down" } }))).toEqual({ type: "error", error: { type: "rate_limit_error", message: "slow down" } });
    expect(anthropicError(401, "nope").error).toMatchObject({ type: "authentication_error" });
  });
});

describe("model gateway", () => {
  it("maps tiers and Claude names to the provider's models", () => {
    const p = providerOf(env({ MODEL_PROVIDER: "openai", MODEL_FAST: "small", MODEL_BUILD: "mid", MODEL_DEEP: "big" }));
    expect(mapModel(p, MODES.fast.model)).toBe("small");
    expect(mapModel(p, MODES.deep.model)).toBe("big");
    expect(mapModel(p, "claude-haiku-4-5")).toBe("small");
    expect(mapModel(p, "claude-opus-4-8")).toBe("big");
    expect(mapModel(p, "anything")).toBe("mid");
    // Anthropic with no overrides keeps the Claude ids
    expect(mapModel(providerOf(env({})), MODES.build.model)).toBe(MODES.build.model);
  });

  it("says clearly when there's no key", async () => {
    const r = await callProvider(env({ ANTHROPIC_API_KEY: "" }), "/v1/messages", { method: "POST", body: "{}" });
    expect(r.status).toBe(401);
    expect(r.headers.get("x-should-retry")).toBe("false"); // Claude Code fails the run at once instead of retrying
    expect(JSON.stringify(await r.json())).toContain("Settings → Model provider");
  });

  it("forwards to an Anthropic-compatible gateway with the mapped model and both auth headers", async () => {
    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ id: "m", type: "message", role: "assistant", content: [{ type: "text", text: "hi" }], model: "z", stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 } }));
    });
    const e = env({ ANTHROPIC_BASE_URL: up.url, MODEL_BUILD: "their-sonnet" });
    const r = await callProvider(e, "/v1/messages", {
      method: "POST",
      headers: new Headers({ "anthropic-beta": "some-beta", "anthropic-version": "2023-06-01" }),
      body: JSON.stringify({ model: MODES.build.model, max_tokens: 5, messages: [], fallbacks: [{ model: "x" }] }),
    });
    expect(r.status).toBe(200);
    const s = up.seen[0];
    expect(s.url).toBe("/v1/messages");
    expect(s.headers["x-api-key"]).toBe("key-123");
    expect(s.headers.authorization).toBe("Bearer key-123");
    expect(s.headers["anthropic-beta"]).toBeUndefined(); // betas only go to Anthropic itself
    const sent = JSON.parse(s.body);
    expect(sent.model).toBe("their-sonnet");
    expect(sent.fallbacks).toBeUndefined();
  });

  it("serves the Anthropic SDK from an OpenAI-compatible endpoint, streaming and not", async () => {
    const up = await upstream((s, res) => {
      const body = JSON.parse(s.body);
      if (body.stream) {
        res.writeHead(200, { "content-type": "text/event-stream" });
        res.write(`data: ${JSON.stringify({ choices: [{ delta: { content: "streamed " } }] })}\n\n`);
        res.write(`data: ${JSON.stringify({ choices: [{ delta: { content: "reply" }, finish_reason: "stop" }] })}\n\n`);
        res.end("data: [DONE]\n\n");
        return;
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: `you said ${body.messages.at(-1).content}` } }], usage: { prompt_tokens: 4, completion_tokens: 3 } }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_FAST: "llama", MODEL_BUILD: "llama", MODEL_DEEP: "llama" });
    const client = new Anthropic({ apiKey: "via-gateway", baseURL: "http://model-gateway.invalid", fetch: gatewayFetch(() => e), maxRetries: 0 });

    const msg = await client.messages.create({ model: MODES.fast.model, max_tokens: 50, messages: [{ role: "user", content: "ping" }] });
    expect(msg.content).toEqual([{ type: "text", text: "you said ping" }]);
    expect(msg.usage.output_tokens).toBe(3);
    expect(up.seen[0].url).toBe("/v1/chat/completions");
    expect(up.seen[0].headers.authorization).toBe("Bearer key-123");
    expect(JSON.parse(up.seen[0].body).model).toBe("llama");

    const final = await client.messages.stream({ model: MODES.fast.model, max_tokens: 50, messages: [{ role: "user", content: "go" }] }).finalMessage();
    expect(final.content).toHaveLength(1);
    expect(final.content[0]).toMatchObject({ type: "text", text: "streamed reply" });
    expect(final.stop_reason).toBe("end_turn");
  });

  it("gets JSON out of a provider that has no structured output", async () => {
    expect(jsonOnly('{"a":1}')).toBe('{"a":1}');
    expect(jsonOnly('Here you go:\n```json\n{"a": {"b": 2}}\n```\nHope it helps.')).toBe('{"a": {"b": 2}}');
    expect(jsonOnly('<think>maybe {x}</think>\nSure. {"ok": true} Done.')).toBe('{"ok": true}');
    expect(jsonOnly("no json here")).toBe("no json here");

    // a model that refuses response_format is asked again without it, and its fenced answer is unwrapped
    const up = await upstream((s, res) => {
      const body = JSON.parse(s.body);
      if (body.response_format) {
        res.writeHead(400, { "content-type": "application/json" });
        res.end(JSON.stringify({ error: { message: "response_format is not supported by this model" } }));
        return;
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: '```json\n{"kind":"design"}\n```' } }] }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_FAST: "m", MODEL_BUILD: "m", MODEL_DEEP: "m" });
    const body = { model: MODES.deep.model, max_tokens: 100, output_config: { format: { type: "json_schema", schema: { type: "object" } } }, messages: [{ role: "user", content: "design" }] };
    const r = await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify(body) });
    expect(r.status).toBe(200);
    expect(((await r.json()) as any).content).toEqual([{ type: "text", text: '{"kind":"design"}' }]);
    expect(up.seen).toHaveLength(2);
    expect(JSON.parse(up.seen[1].body).response_format).toBeUndefined();
    expect(JSON.parse(up.seen[1].body).messages[0].content).toContain("JSON Schema"); // still told what to return

    // ordinary text answers are left alone
    const plain = await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify({ model: MODES.fast.model, max_tokens: 10, messages: [{ role: "user", content: "hi" }] }) });
    expect(((await plain.json()) as any).content[0].text).toContain("```json");
  });

  it("passes provider errors back in Anthropic form, and answers models and token counts itself", async () => {
    const up = await upstream((_s, res) => {
      res.writeHead(429, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "quota" } }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: up.url, MODEL_FAST: "a", MODEL_BUILD: "b", MODEL_DEEP: "c" });
    const r = await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify({ model: "x", max_tokens: 1, messages: [] }) });
    expect(r.status).toBe(429);
    expect(await r.json()).toEqual({ type: "error", error: { type: "rate_limit_error", message: "quota" } });
    expect(up.seen[0].url).toBe("/v1/chat/completions"); // /v1 added when the base has no version

    const models = (await (await callProvider(e, "/v1/models?limit=1", { method: "GET" })).json()) as any;
    expect(models.data.map((m: { id: string }) => m.id)).toEqual([MODES.fast.model, MODES.build.model, MODES.deep.model]);
    const count = (await (await callProvider(e, "/v1/messages/count_tokens", { method: "POST", body: JSON.stringify({ messages: [{ role: "user", content: "x".repeat(400) }] }) })).json()) as any;
    expect(count.input_tokens).toBeGreaterThan(90);
    expect((await callProvider(e, "/v1/files", { method: "GET" })).status).toBe(404);
  });

  it("only accepts public https provider URLs unless private ones are allowed", async () => {
    await expect(checkProviderUrl("http://api.example.com", false)).rejects.toThrow(/https/);
    await expect(checkProviderUrl("https://127.0.0.1:8796", false)).rejects.toThrow(/private/);
    await expect(checkProviderUrl("https://169.254.169.254/", false)).rejects.toThrow(/private/);
    await expect(checkProviderUrl("https://[::1]/", false)).rejects.toThrow(/private/);
    await expect(checkProviderUrl("https://user:pw@1.1.1.1/", false)).rejects.toThrow(/credentials/);
    expect(await checkProviderUrl("https://1.1.1.1/v1/", false)).toBe("https://1.1.1.1/v1");
    expect(await checkProviderUrl("http://192.168.1.5:11434/v1", true)).toBe("http://192.168.1.5:11434/v1");
  });
});

describe("agent auth", () => {
  it("uses the run token and proxy without a subscription", () => {
    const out = agentEnv({ PATH: "/bin", ANTHROPIC_API_KEY: "real", CLAUDE_CODE_OAUTH_TOKEN: "leak" }, "run-token", "http://proxy", "/cfg");
    expect(out.ANTHROPIC_API_KEY).toBe("run-token");
    expect(out.ANTHROPIC_BASE_URL).toBe("http://proxy");
    expect(out.CLAUDE_CODE_OAUTH_TOKEN).toBeUndefined();
  });

  it("uses the subscription token instead of the proxy when one is set", () => {
    const out = agentEnv({ PATH: "/bin", ANTHROPIC_API_KEY: "real" }, "run-token", "http://proxy", "/cfg", "sk-ant-oat01-abc");
    expect(out.CLAUDE_CODE_OAUTH_TOKEN).toBe("sk-ant-oat01-abc");
    expect(out.ANTHROPIC_API_KEY).toBeUndefined();
    expect(out.ANTHROPIC_BASE_URL).toBeUndefined();
  });
});

// a db with nothing learned yet (compact.ts reads learned windows from kv)
const emptyDb = () => ({ prepare: () => ({ bind: () => ({ first: async () => null }) }) }) as unknown as Env["DB"];

describe("the real context window (F2)", () => {
  afterEach(() => forgetModelLists());

  it("assumes Claude's window only for Anthropic itself, prefers the setting, then the provider's list", async () => {
    // Anthropic itself: the known window, no lookup
    expect(await listedWindow(env({}), MODES.build.model)).toBe(1_000_000);
    // a compatible gateway serving the Claude ids: asked for its OpenAI-style list (vLLM's max_model_len)
    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ data: [{ id: "local-build", max_model_len: 32768 }, { id: "local-fast", max_model_len: 16384 }] }));
    });
    const e = env({ ANTHROPIC_BASE_URL: up.url, MODEL_BUILD: "local-build", MODEL_FAST: "local-fast" });
    expect(await listedWindow(e, "local-build")).toBe(32768);
    expect(await listedWindow(e, MODES.build.model)).toBeNull(); // never 1,000,000 for a gateway
    expect(up.seen[0].url).toBe("/v1/models");
    expect(up.seen[0].headers["x-api-key"]).toBe("key-123");
    // the setting wins over the list; a tier's own setting over the general one
    expect(await listedWindow({ ...e, MODEL_CONTEXT_WINDOW: "65536" }, "local-build")).toBe(65536);
    const tiered = { ...e, MODEL_CONTEXT_WINDOW: "65536", MODEL_CONTEXT_WINDOW_FAST: "8192" };
    expect(await listedWindow(tiered, "local-fast")).toBe(8192);
    expect(await listedWindow(tiered, MODES.fast.model)).toBe(8192);
    expect(await listedWindow(tiered, MODES.deep.model)).toBe(65536);
    // one provider model for every tier: the smallest tier setting
    const same = env({ ANTHROPIC_BASE_URL: up.url, MODEL_FAST: "m", MODEL_BUILD: "m", MODEL_DEEP: "m", MODEL_CONTEXT_WINDOW_DEEP: "40000", MODEL_CONTEXT_WINDOW_BUILD: "30000" });
    expect(configuredWindow(same, "m")).toBe(30000);
    expect(configuredWindow(env({ MODEL_CONTEXT_WINDOW: "nonsense" }), "m")).toBeNull();
  });

  it("reads the window from an OpenAI-compatible list", async () => {
    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ data: [{ id: "qwen", max_model_len: 131072 }] }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_BUILD: "qwen" });
    expect(await listedWindow(e, "qwen")).toBe(131072);
    expect(up.seen[0].headers["x-api-key"]).toBeUndefined();
  });

  it("tells the harness a small window: compaction under it, and replies that fit", () => {
    const small = harnessWindowEnv({ window: 32768 });
    expect(small.CLAUDE_CODE_MAX_CONTEXT_TOKENS).toBe("32768");
    expect(small.CLAUDE_CODE_MAX_OUTPUT_TOKENS).toBe("8192"); // at most a quarter of the window
    expect(small.CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE).toBe(String(32768 - 8192));
    // the harness raises any auto-compact window under 100k to 100k, so a percentage brings the point down
    expect(small.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe(String(HARNESS_MIN_COMPACT_WINDOW));
    const pct = Number(small.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE);
    const compactAt = (HARNESS_MIN_COMPACT_WINDOW * pct) / 100; // the harness's formula at its most generous
    expect(compactAt + 8192).toBeLessThanOrEqual(32768);
    expect(compactAt).toBeGreaterThan(32768 * 0.5);

    const big = harnessWindowEnv({ window: 131072, maxOutput: 8000 });
    expect(big.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe("131072");
    expect(big.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE).toBeUndefined();
    expect(big.CLAUDE_CODE_MAX_OUTPUT_TOKENS).toBe("8000");
  });

  it("puts the limits in the agent's environment only on the gateway path", async () => {
    const limits = { window: 32768 };
    const out = agentEnv({ PATH: "/bin" }, "run-token", "http://proxy", "/cfg", undefined, limits);
    expect(out.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe("100000");
    expect(out.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE).toBeDefined();
    expect(out.CLAUDE_CODE_MAX_CONTEXT_TOKENS).toBe("32768");
    // the Claude plan talks to Anthropic itself: its own window is right
    const sub = agentEnv({ PATH: "/bin" }, "run-token", "http://proxy", "/cfg", "sk-ant-oat01-abc", limits);
    expect(sub.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBeUndefined();
    expect(sub.CLAUDE_CODE_MAX_CONTEXT_TOKENS).toBeUndefined();
    // nothing for Anthropic itself; for a gateway the configured window, the smallest among the run's tiers
    expect(await harnessLimits(env({}), ["build"])).toBeUndefined();
    const gw = env({ ANTHROPIC_BASE_URL: "http://127.0.0.1:9", MODEL_CONTEXT_WINDOW: "65536", MODEL_CONTEXT_WINDOW_FAST: "32768", MODEL_MAX_OUTPUT_TOKENS: "4096", DB: emptyDb() });
    expect(await harnessLimits(gw, ["build", "fast"])).toEqual({ window: 32768, maxOutput: 4096 });
    expect(await harnessLimits(gw, ["build"])).toEqual({ window: 65536, maxOutput: 4096 });
  });
});

/** A Chat Completions SSE body from chunks, cut every `every` bytes to prove nothing depends on chunk edges. */
function chatStream(chunks: unknown[], every = 7): ReadableStream<Uint8Array> {
  const bytes = new TextEncoder().encode(chunks.map((c) => `data: ${JSON.stringify(c)}\n\n`).join("") + "data: [DONE]\n\n");
  return new ReadableStream<Uint8Array>({
    start(c) {
      for (let i = 0; i < bytes.length; i += every) c.enqueue(bytes.slice(i, i + every));
      c.close();
    },
  });
}
const textOf = (events: Record<string, any>[]) =>
  events
    .filter((e) => e.type === "content_block_delta" && e.delta.type === "text_delta")
    .map((e) => e.delta.text)
    .join("");

const PERSIAN =
  "گزارش ماهانهٔ حسابداری شرکت باید تا پایان هفته آماده شود. لطفاً فاکتورهای خرید و فروش را با دفتر کل تطبیق دهید و هر اختلافی را با ذکر شمارهٔ سند و تاریخ آن گزارش کنید. مبلغ کل فروش این ماه ۱۲۵٬۴۰۰٬۰۰۰ ریال است و باید با صورت حساب بانکی مقایسه شود.";

describe("OpenAI translation hardening (F4)", () => {
  afterEach(() => forgetModelLists());

  it("never turns invalid tool arguments into an empty call", async () => {
    const m = fromChatResponse({ choices: [{ finish_reason: "tool_calls", message: { tool_calls: [{ id: "c1", function: { name: "Write", arguments: '{"file_path": "/a", "content": "unterminated' } }, { id: "c2", function: { name: "Ls", arguments: "" } }] } }] }, "m");
    const [bad, none] = m.content as { input: unknown }[];
    expect(bad.input).not.toEqual({});
    expect(unparsedToolInput(bad.input)).toEqual({ raw: '{"file_path": "/a", "content": "unterminated', len: 44 });
    expect(none.input).toEqual({}); // a tool without arguments is still fine
    // JSON that isn't an object isn't a tool input either
    expect(unparsedToolInput(((fromChatResponse({ choices: [{ message: { tool_calls: [{ id: "c", function: { name: "x", arguments: "[1,2]" } }] } }] }, "m").content as any[])[0]).input)).not.toBeNull();

    // streamed: one input_json_delta at the end of the block, the stand-in when the text doesn't parse
    const events = sseEvents(
      await readAll(
        fromChatStream(
          chatStream([
            { choices: [{ delta: { tool_calls: [{ index: 0, id: "c1", function: { name: "Write", arguments: '{"file_path": ' } }] } }] },
            { choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: "/a}" } }] }, finish_reason: "tool_calls" }] },
          ]),
          "m",
        ),
      ),
    );
    const deltas = events.filter((e) => e.type === "content_block_delta") as any[];
    expect(deltas).toHaveLength(1);
    expect(unparsedToolInput(JSON.parse(deltas[0].delta.partial_json))).toEqual({ raw: '{"file_path": /a}', len: 17 });

    // the Anthropic SDK (the chat lane) gets that input without a parse error
    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write(`data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, id: "c9", function: { name: "read", arguments: "{path: a" } }] } }] })}\n\n`);
      res.end(`data: ${JSON.stringify({ choices: [{ delta: {}, finish_reason: "tool_calls" }] })}\n\ndata: [DONE]\n\n`);
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_BUILD: "m" });
    const client = new Anthropic({ apiKey: "x", baseURL: "http://model-gateway.invalid", fetch: gatewayFetch(() => e), maxRetries: 0 });
    const final = await client.messages.stream({ model: MODES.build.model, max_tokens: 50, messages: [{ role: "user", content: "go" }], tools: [{ name: "read", input_schema: { type: "object" } }] }).finalMessage();
    expect(unparsedToolInput((final.content[0] as { input: unknown }).input)).toEqual({ raw: "{path: a", len: 8 });
  });

  it("asks for strict tools, and asks again without them when a server refuses", async () => {
    const up = await upstream((s, res) => {
      const body = JSON.parse(s.body);
      if (body.tools?.some((t: any) => t.function.strict)) {
        res.writeHead(400, { "content-type": "application/json" });
        res.end(JSON.stringify({ error: { message: "strict is not supported" } }));
        return;
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: "ok" } }] }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_BUILD: "m" });
    const r = await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify({ model: MODES.build.model, max_tokens: 10, messages: [{ role: "user", content: "hi" }], tools: [{ name: "read", input_schema: { type: "object" } }] }) });
    expect(r.status).toBe(200);
    expect(up.seen).toHaveLength(2);
    expect(JSON.parse(up.seen[0].body).tools[0].function.strict).toBe(true);
    expect(JSON.parse(up.seen[1].body).tools[0].function).toEqual({ name: "read", description: "", parameters: { type: "object" } });
  });

  it("drops reasoning deltas and <think> spans, even split across chunks", async () => {
    const events = sseEvents(
      await readAll(
        fromChatStream(
          chatStream(
            [
              { choices: [{ delta: { reasoning_content: "Let me think about this." } }] },
              { choices: [{ delta: { content: "<thi" } }] },
              { choices: [{ delta: { content: "nk>the user wants a 2 < 3 check</th" } }] },
              { choices: [{ delta: { content: "ink>\n\nYes, 2 < 3. <" } }] },
              { choices: [{ delta: { content: "b>Done</b>" }, finish_reason: "stop" }] },
            ],
            5,
          ),
          "m",
        ),
      ),
    );
    expect(textOf(events)).toBe("Yes, 2 < 3. <b>Done</b>");
    expect(JSON.stringify(events)).not.toContain("think");
    // a reply that is only thinking opens no text block at all
    const only = sseEvents(await readAll(fromChatStream(chatStream([{ choices: [{ delta: { reasoning_content: "hm" } }] }, { choices: [{ delta: { content: "<think>hm</think>" }, finish_reason: "stop" }] }]), "m")));
    expect(only.filter((x) => x.type === "content_block_start")).toHaveLength(0);
    // not streamed either
    const m = fromChatResponse({ choices: [{ message: { content: "<think>plan</think>\nThe answer.", reasoning_content: "more" } }] }, "m");
    expect(m.content).toEqual([{ type: "text", text: "The answer." }]);
    const s = new ThinkStripper();
    expect(s.push("a <thin") + s.push("g> b") + s.flush()).toBe("a <thing> b");
  });

  it("estimates Persian and Arabic at least twice as dense as characters / 4", () => {
    const body = { system: "", messages: [{ role: "user", content: PERSIAN }] };
    const old = Math.ceil(JSON.stringify(body.messages).length / 4 + JSON.stringify(body.system).length / 4);
    expect(estimateTokens(body)).toBeGreaterThanOrEqual(2 * old);
    expect(estimateTokens({ messages: [{ role: "user", content: "مراجعة الحسابات الشهرية للشركة قبل نهاية الأسبوع" }] })).toBeGreaterThan(30);
    // English stays near characters / 4, and an image costs a fixed amount, not its bytes
    const en = estimateTokens({ messages: [{ role: "user", content: "a".repeat(400) }] });
    expect(en).toBeGreaterThan(100);
    expect(en).toBeLessThan(130);
    const img = estimateTokens({ messages: [{ role: "user", content: [{ type: "image", source: { type: "base64", media_type: "image/png", data: "A".repeat(100_000) } }] }] });
    expect(img).toBeLessThan(IMAGE_TOKENS + 100);
  });

  it("counts tokens with the server's tokenizer when it has one", async () => {
    const vllm = await upstream((s, res) => {
      if (s.url === "/tokenize") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify({ count: 1234, max_model_len: 32768 }));
        return;
      }
      res.writeHead(404).end();
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${vllm.url}/v1`, MODEL_BUILD: "qwen" });
    const count = (await (await callProvider(e, "/v1/messages/count_tokens", { method: "POST", body: JSON.stringify({ model: MODES.build.model, system: "Be brief.", messages: [{ role: "user", content: PERSIAN }], tools: [{ name: "read", input_schema: { type: "object" } }] }) })).json()) as any;
    expect(count.input_tokens).toBe(1234);
    const sent = JSON.parse(vllm.seen[0].body);
    expect(sent.model).toBe("qwen");
    expect(sent.messages[0]).toEqual({ role: "system", content: "Be brief." });
    expect(sent.tools[0].function.name).toBe("read");

    // LiteLLM's counter when /tokenize isn't there; no counter at all: the estimate, without asking again each time
    const litellm = await upstream((s, res) => {
      if (s.url === "/utils/token_counter") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify({ total_tokens: 77 }));
        return;
      }
      res.writeHead(404).end();
    });
    const e2 = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${litellm.url}/v1`, MODEL_BUILD: "m" });
    expect(await countTokens(e2, { messages: [{ role: "user", content: "hi" }] })).toBe(77);
    const none = await upstream((_s, res) => res.writeHead(404).end());
    const e3 = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${none.url}/v1`, MODEL_BUILD: "m" });
    const body = { messages: [{ role: "user", content: PERSIAN }] };
    expect(await countTokens(e3, body)).toBe(estimateTokens(body));
    expect(await countTokens(e3, body)).toBe(estimateTokens(body));
    expect(none.seen).toHaveLength(2); // both endpoints tried once, then remembered as absent
  });

  it("moves tool-result images into a user message for the vision tiers only", async () => {
    const body = {
      model: MODES.build.model,
      max_tokens: 10,
      messages: [
        { role: "user", content: "look at the scan" },
        { role: "assistant", content: [{ type: "tool_use", id: "t1", name: "Read", input: { file_path: "/w/scan.png" } }] },
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: [{ type: "text", text: "scan.png" }, { type: "image", source: { type: "base64", media_type: "image/png", data: "QUJD" } }] }] },
      ],
    };
    const plain = toChatRequest(body, "m").messages as any[];
    expect(plain.at(-1)).toEqual({ role: "tool", tool_call_id: "t1", content: "scan.png\n[image]" });
    const hoisted = toChatRequest(body, "m", { hoistToolImages: true }).messages as any[];
    expect(hoisted.at(-2)).toEqual({ role: "tool", tool_call_id: "t1", content: "scan.png\n[image: in the next message]" });
    expect(hoisted.at(-1)).toEqual({ role: "user", content: [{ type: "text", text: "Images from the tool results above:" }, { type: "image_url", image_url: { url: "data:image/png;base64,QUJD" } }] });

    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: "a scan" } }] }));
    });
    const e = env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${up.url}/v1`, MODEL_FAST: "small", MODEL_BUILD: "vl", MODEL_VISION_TIERS: "build, deep" });
    expect(visionTiers(e)).toEqual(new Set(["build", "deep"]));
    await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify(body) });
    await callProvider(e, "/v1/messages", { method: "POST", body: JSON.stringify({ ...body, model: MODES.fast.model }) });
    expect(JSON.parse(up.seen[0].body).messages.at(-1).role).toBe("user");
    expect(JSON.parse(up.seen[1].body).messages.at(-1).role).toBe("tool");
  });
});

describe("the Anthropic-compatible path (F3)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    forgetModelLists();
  });

  const structured = { model: MODES.deep.model, max_tokens: 100, system: "You plan.", output_config: { format: { type: "json_schema", schema: { type: "object", properties: { kind: { type: "string" } } } } }, messages: [{ role: "user", content: "design" }] };
  const reply = (text: string) => ({ id: "m", type: "message", role: "assistant", model: "x", content: [{ type: "text", text }], stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 } });

  it("asks again without structured output when a server refuses it, and unwraps the JSON", async () => {
    const up = await upstream((s, res) => {
      if (JSON.parse(s.body).output_config) {
        res.writeHead(422, { "content-type": "application/json" });
        res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "output_config: extra fields not permitted" } }));
        return;
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify(reply('<think>ok</think>Sure:\n```json\n{"kind":"design"}\n```')));
    });
    const e = env({ ANTHROPIC_BASE_URL: up.url, MODEL_DEEP: "glm" });
    const r = await callProvider(e, "/v1/messages?beta=true", { method: "POST", body: JSON.stringify(structured) });
    expect(r.status).toBe(200);
    expect(((await r.json()) as any).content).toEqual([{ type: "text", text: '{"kind":"design"}' }]);
    expect(up.seen).toHaveLength(2);
    expect(up.seen[1].url).toBe("/v1/messages?beta=true");
    const again = JSON.parse(up.seen[1].body);
    expect(again.output_config).toBeUndefined();
    expect(again.model).toBe("glm");
    expect(again.system).toContain("You plan.");
    expect(again.system).toContain("JSON Schema"); // still told what to return
    expect(again.system).toContain('"kind"');

    // a refusal for another reason is the server's own answer, not retried
    const plainBody = { model: MODES.deep.model, max_tokens: 1, messages: [] };
    const other = await upstream((_s, res) => {
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "messages: at least one message is required" } }));
    });
    const r2 = await callProvider(env({ ANTHROPIC_BASE_URL: other.url }), "/v1/messages", { method: "POST", body: JSON.stringify(plainBody) });
    expect(r2.status).toBe(400);
    expect(other.seen).toHaveLength(1);
  });

  it("estimates token counts when the server has no count_tokens", async () => {
    for (const status of [404, 405]) {
      const up = await upstream((_s, res) => res.writeHead(status).end());
      const e = env({ ANTHROPIC_BASE_URL: up.url });
      const body = { model: MODES.build.model, messages: [{ role: "user", content: PERSIAN }] };
      const r = await callProvider(e, "/v1/messages/count_tokens", { method: "POST", body: JSON.stringify(body) });
      expect(r.status).toBe(200);
      expect(((await r.json()) as any).input_tokens).toBe(estimateTokens(body));
      forgetModelLists();
    }
  });

  it("sends the session to a gateway, never to Anthropic", async () => {
    const up = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify(reply("hi")));
    });
    const body = JSON.stringify({ model: MODES.build.model, max_tokens: 5, messages: [{ role: "user", content: "hi" }] });
    await callProvider(env({ ANTHROPIC_BASE_URL: up.url }), "/v1/messages", { method: "POST", headers: new Headers({ [SESSION_HEADER]: "run_1" }), body });
    expect(up.seen[0].headers[SESSION_HEADER]).toBe("run_1");
    // the OpenAI path too
    const oa = await upstream((_s, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ choices: [{ finish_reason: "stop", message: { content: "hi" } }] }));
    });
    await callProvider(env({ MODEL_PROVIDER: "openai", ANTHROPIC_BASE_URL: `${oa.url}/v1`, MODEL_BUILD: "m" }), "/v1/messages", { method: "POST", headers: new Headers({ [SESSION_HEADER]: "chat_9" }), body });
    expect(oa.seen[0].headers[SESSION_HEADER]).toBe("chat_9");

    // harness calls: the run proxy names the run, whatever the machine sends
    const tokens = new RunTokens();
    const t = tokens.issue("run_42", "chat_7");
    const res = await forwardModelCall({ ...makeHarness().ctx.env, ANTHROPIC_BASE_URL: up.url }, tokens, new Request("http://internal/v1/messages", { method: "POST", headers: { "x-api-key": t, [SESSION_HEADER]: "spoofed", "anthropic-version": "2023-06-01" }, body }));
    expect(res.status).toBe(200);
    expect(up.seen.at(-1)!.headers[SESSION_HEADER]).toBe("run_42");
  });

  it("leaves the official host's request exactly as it was", async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((async (url: string, init: RequestInit) => {
      sent.push({ url, init });
      return new Response(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "nope" } }), { status: url.includes("count_tokens") ? 404 : 400, headers: { "content-type": "application/json" } });
    }) as typeof fetch);
    const e = env({});
    const call = (path: string, b: unknown, session?: string) =>
      callProvider(e, path, { method: "POST", headers: new Headers({ "anthropic-version": "2023-06-01", "anthropic-beta": "b1", ...(session ? { [SESSION_HEADER]: session } : {}) }), body: JSON.stringify(b) });
    const r1 = await call("/v1/messages", structured);
    const r2 = await call("/v1/messages", structured, "run_1");
    const r3 = await call("/v1/messages/count_tokens", { model: MODES.build.model, messages: [] }, "run_1");
    // no retry and no estimate: Anthropic's answers come back as they are
    expect([r1.status, r2.status, r3.status]).toEqual([400, 400, 404]);
    expect(sent).toHaveLength(3);
    const seen = (i: number) => ({ url: sent[i].url, method: sent[i].init.method, body: sent[i].init.body, redirect: sent[i].init.redirect, headers: [...new Headers(sent[i].init.headers)] });
    expect(seen(0)).toEqual(seen(1));
    expect(seen(0)).toEqual({
      url: "https://api.anthropic.com/v1/messages",
      method: "POST",
      body: JSON.stringify(structured),
      redirect: "error",
      headers: [
        ["anthropic-beta", "b1"],
        ["anthropic-version", "2023-06-01"],
        ["content-type", "application/json"],
        ["x-api-key", "key-123"],
      ],
    });
    expect(seen(2).headers.map(([k]) => k)).not.toContain(SESSION_HEADER);
  });
});
