import { describe, expect, it } from "vitest";
import { redactRequest, redactText } from "../src/redact.ts";
import { addRule, matchRule, withRules } from "../src/rules.ts";
import { addSecret, knownSecretValues, listSecrets, secretFor } from "../src/secrets.ts";
import { Vault } from "../src/vault.ts";
import { makeHarness } from "./helpers.ts";
import { join } from "node:path";
import { readFileSync, statSync } from "node:fs";

describe("vault", () => {
  it("seals and opens; the key file is private", () => {
    const h = makeHarness();
    const file = join(h.dataDir, "k", "secret.key");
    const v = new Vault(file);
    const sealed = v.seal("hunter2-hunter2");
    expect(sealed).not.toContain("hunter2");
    expect(new Vault(file).open(sealed)).toBe("hunter2-hunter2");
    expect(statSync(file).mode & 0o777).toBe(0o600);
    expect(readFileSync(file, "utf8").trim().length).toBeGreaterThan(40);
  });
});

describe("secrets", () => {
  it("stores write-only values and resolves the header per host, chat first", async () => {
    const h = makeHarness();
    await addSecret(h.ctx, { preset: "github", value: "ghp_global_token_value_1234567890" });
    await addSecret(h.ctx, { name: "Chat key", hosts: "api.example.com, *.svc.example.com", scheme: "bearer", value: "chat-secret-value", chatId: "chat_1" });
    const list = await listSecrets(h.ctx.db);
    expect(JSON.stringify(list)).not.toContain("token_value");
    expect(list.map((s) => s.name)).toEqual(["GitHub", "Chat key"]);
    const gh = await secretFor(h.ctx.env, "chat_9", "github.com");
    expect(gh?.header).toBe("authorization");
    expect(Buffer.from(gh!.value.replace("Basic ", ""), "base64").toString()).toBe("x-access-token:ghp_global_token_value_1234567890");
    expect((await secretFor(h.ctx.env, "chat_1", "a.svc.example.com"))?.value).toBe("Bearer chat-secret-value");
    expect(await secretFor(h.ctx.env, "chat_2", "api.example.com")).toBeNull();
    expect(await knownSecretValues(h.ctx.env)).toContain("chat-secret-value");
  });
});

describe("redaction", () => {
  it("replaces stored values and key formats, but leaves thinking blocks alone", () => {
    expect(redactText("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123 ok", []).text).toBe("key [redacted] ok");
    expect(redactText("my value is chat-secret-value!", ["chat-secret-value"])).toEqual({ text: "my value is [redacted]!", count: 1 });
    const body = JSON.stringify({
      model: "m",
      system: [{ type: "text", text: "token chat-secret-value" }],
      messages: [
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "ghp_abcdefghijklmnopqrstuvwxyz0123456789" }] },
        { role: "assistant", content: [{ type: "thinking", thinking: "chat-secret-value", signature: "sig" }, { type: "tool_use", id: "t2", name: "bash", input: { command: "echo chat-secret-value" } }] },
      ],
    });
    const r = redactRequest(body, ["chat-secret-value"]);
    expect(r.count).toBe(3);
    const out = JSON.parse(r.body);
    expect(out.system[0].text).toBe("token [redacted]");
    expect(out.messages[0].content[0].content).toBe("[redacted]");
    expect(out.messages[1].content[0].thinking).toBe("chat-secret-value"); // signed: untouched
    expect(out.messages[1].content[1].input.command).toBe("echo [redacted]");
    expect(redactRequest(JSON.stringify({ messages: [{ role: "user", content: "hello" }] }), ["chat-secret-value"]).count).toBe(0);
  });
});

describe("rules", () => {
  it("block beats ask, per bot or for everyone, and tighten a decision", async () => {
    const h = makeHarness();
    await addRule(h.ctx.db, { kind: "command", pattern: "terraform apply", action: "ask" });
    await addRule(h.ctx.db, { kind: "command", pattern: "/rm\\s+-rf\\s+\\/data/", action: "block", note: "prod data" });
    await addRule(h.ctx.db, { kind: "tool", pattern: "mcp__github__*", action: "ask", botId: "bot_a" });
    await addRule(h.ctx.db, { kind: "host", pattern: "*.evil.test", action: "block" });
    expect((await matchRule(h.ctx.db, "command", "cd x && TERRAFORM APPLY -auto-approve"))?.action).toBe("ask");
    expect(await withRules(h.ctx.db, { action: "allow" }, "command", "rm -rf /data/x")).toEqual({ action: "deny", reason: 'blocked by your rule "/rm\\s+-rf\\s+\\/data/" (prod data)' });
    expect((await withRules(h.ctx.db, { action: "allow" }, "tool", "mcp__github__create_issue", "bot_a")).action).toBe("ask");
    expect((await withRules(h.ctx.db, { action: "allow" }, "tool", "mcp__github__create_issue", "bot_b")).action).toBe("allow");
    expect((await matchRule(h.ctx.db, "host", "x.evil.test"))?.action).toBe("block");
    expect(await matchRule(h.ctx.db, "host", "evil.test")).toBeNull();
    await expect(addRule(h.ctx.db, { kind: "command", pattern: "/(/", action: "block" })).rejects.toThrow(/regex/);
  });
});
