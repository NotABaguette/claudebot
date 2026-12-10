import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery } from "../src/agents.ts";
import { type LaneTransport, type ModelReply, type Msg, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { effectivePolicy } from "../src/policy.ts";
import { YOLO_NOTE } from "../src/prompts.ts";
import { type Harness, jsonReply, makeHarness, req, sse, until } from "./helpers.ts";

/**
 * YOLO mode: a switch on one chat. While it is on, nothing in that chat waits for the user's approval and the
 * bots are told not to stop for questions. What the user set explicitly still holds: their rules, a bot whose
 * machine access is off, and turning the mode off again.
 */

let h: Harness;
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};
const exec = (command: string, botId = "eng", chat = "c1") => handle(req("POST", `/chats/${chat}/machine/exec`, { command, botId }), h.ctx).then(sse);
const pendingNow = () => h.ctx.approvals.list("pending");
const out = (events: any[]) => events.filter((e) => e.type === "output").map((e) => e.data).join("");
const PUSH = "git push origin main || echo pushed-anyway";

beforeEach(async () => {
  h = makeHarness({ approvalTimeoutMs: 300 });
  (h.ctx.client as any).messages.create = async () => jsonReply({ memory_ops: [], skill_ops: [] });
  await call("PUT", "/bots/lead", { id: "lead", name: "Lead", role: "Coordinates", mode: "fast", machine: "askRisky" });
  await call("PUT", "/bots/eng", { id: "eng", name: "Engineer", role: "Writes code", mode: "fast", machine: "askRisky" });
  await call("PUT", "/bots/careful", { id: "careful", name: "Careful", role: "Asks every time", mode: "fast", machine: "askAlways" });
  await call("PUT", "/bots/reader", { id: "reader", name: "Reader", role: "Reads only", mode: "fast", machine: "off" });
  await call("PUT", "/chats/c1", { id: "c1", title: "Launch", botIds: ["lead", "eng", "careful", "reader"], leadId: "lead", talk: "lead" });
  await call("PUT", "/chats/c2", { id: "c2", title: "Other team", botIds: ["lead", "eng"], leadId: "lead", talk: "lead" });
});
afterEach(async () => {
  setLaneTransport(null);
  await h.settle();
  await until(() => activeIds().length === 0);
  await h.settle();
});

describe("YOLO mode", () => {
  it("is off until you turn it on, for one chat, and on the record", async () => {
    expect((await call("GET", "/chats/c1")).body.yolo).toBeUndefined();
    const waiting = exec(PUSH);
    await until(async () => (await pendingNow()).length === 1);
    await call("POST", `/approvals/${(await pendingNow())[0].id}`, { allow: false });
    expect((await waiting).at(-1)).toMatchObject({ type: "denied" });

    expect((await call("POST", "/chats/c1/yolo", { on: true })).body).toEqual({ yolo: true });
    expect((await call("GET", "/chats/c1")).body.yolo).toBe(true);
    expect(await h.ctx.db.prepare("SELECT actor, target FROM audit WHERE action = 'chat.yolo_on'").first()).toMatchObject({ actor: "app", target: "c1" });

    // the risky command now runs with nobody asked, and the audit log says it ran under YOLO mode
    const events = await exec(PUSH);
    expect(out(events)).toContain("pushed-anyway");
    expect(events.map((e) => e.type)).not.toContain("approval");
    expect(await pendingNow()).toHaveLength(0);
    const ran = await h.ctx.db.prepare("SELECT detail FROM audit WHERE action = 'exec' ORDER BY at DESC LIMIT 1").first<{ detail: string }>();
    expect(JSON.parse(ran!.detail)).toMatchObject({ decision: "allow", yolo: true });

    // only in that chat
    const other = exec(PUSH, "eng", "c2");
    await until(async () => (await pendingNow()).length === 1);
    await call("POST", `/approvals/${(await pendingNow())[0].id}`, { allow: false });
    await other;
  });

  it("covers a bot that asks every time, for commands and file changes, but not a bot with no machine access", async () => {
    await call("POST", "/chats/c1/yolo", { on: true });
    expect(out(await exec("echo hello", "careful"))).toContain("hello");
    expect(await pendingNow()).toHaveLength(0);
    // a file change by the bot that normally asks before every change
    const write = await call("POST", "/chats/c1/machine/files/write", { path: "notes.txt", content: "x", botId: "careful" });
    expect(write.status).toBe(200);
    expect(await pendingNow()).toHaveLength(0);
    // "off" is what a bot can do, not how it asks: YOLO mode does not hand it the machine
    expect((await exec("ls", "reader")).at(-1)).toMatchObject({ type: "denied" });
    expect((await call("POST", "/chats/c1/machine/files/write", { path: "notes.txt", content: "x", botId: "reader" })).status).toBe(400);
    expect(effectivePolicy("off", true)).toBe("off");
    expect(effectivePolicy("askAlways", true)).toBe("free");
    expect(effectivePolicy("askRisky", false)).toBe("askRisky");
  });

  it("leaves your own rules standing: a block still blocks, and ask-first still asks", async () => {
    await call("POST", "/chats/c1/yolo", { on: true });
    await call("POST", "/rules", { kind: "command", pattern: "rm -rf ./release", action: "block" });
    await call("POST", "/rules", { kind: "command", pattern: "git push", action: "ask", note: "I push myself" });
    expect((await exec("rm -rf ./release-old")).at(-1)).toMatchObject({ type: "denied" });
    const run = exec(PUSH);
    await until(async () => (await pendingNow()).length === 1);
    expect((await pendingNow())[0].reason).toContain("asks first");
    await call("POST", `/approvals/${(await pendingNow())[0].id}`, { allow: true });
    expect(out(await run)).toContain("pushed-anyway");
  });

  it("stops applying the moment it is turned off, and a client that doesn't know the setting can't change it", async () => {
    await call("POST", "/chats/c1/yolo", { on: true });
    // an older client saves the team without the field: it stays as it was
    await call("PUT", "/chats/c1", { id: "c1", title: "Renamed", botIds: ["lead", "eng", "careful", "reader"], leadId: "lead" });
    expect((await call("GET", "/chats/c1")).body.yolo).toBe(true);

    await call("PUT", "/chats/c1", { id: "c1", title: "Renamed", botIds: ["lead", "eng", "careful", "reader"], leadId: "lead", yolo: false });
    expect((await call("GET", "/chats/c1")).body.yolo).toBe(false);
    expect(await h.ctx.db.prepare("SELECT target FROM audit WHERE action = 'chat.yolo_off'").first()).toMatchObject({ target: "c1" });
    const run = exec(PUSH);
    await until(async () => (await pendingNow()).length === 1);
    await call("POST", `/approvals/${(await pendingNow())[0].id}`, { allow: false });
    await run;
    expect((await call("POST", "/chats/nope/yolo", { on: true })).status).toBe(404);
  });

  it("tells the bots they are trusted to act, and not to stop for questions", async () => {
    const bodies: Record<string, any>[] = [];
    const transport: LaneTransport = async (_ctx, body, onText) => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      onText("ok");
      return { message: { role: "assistant", content: [{ type: "text", text: "ok" }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 } as ModelReply;
    };
    setLaneTransport(transport);
    const send = async (text: string) => expect((await call("POST", "/chats/c1/messages", { clientId: `y-${Math.random().toString(36).slice(2)}`, text })).status).toBe(202);
    const idle = async () => {
      for (let calm = 0; calm < 3; ) {
        await h.settle();
        calm = (await call("GET", "/chats")).body.some((c: any) => c.busy) ? 0 : calm + 1;
        await new Promise((r) => setTimeout(r, 5));
      }
    };
    await send("hello");
    await idle();
    expect(JSON.stringify(bodies[0].system)).not.toContain("YOLO mode is on");
    await call("POST", "/chats/c1/yolo", { on: true });
    await send("hello again");
    await idle();
    expect(JSON.stringify(bodies[1].system)).toContain("YOLO mode is on for this team: the user has chosen not to be asked.");
    for (const rule of ["the care is yours to take", "Don't stop to ask for confirmation or to clarify.", "being trusted to act is not being asked to do more", "The user's own rules still apply"]) expect(YOLO_NOTE).toContain(rule);
  });

  it("reaches background runs too, and is read at every step", async () => {
    await call("POST", "/chats/c1/yolo", { on: true });
    const decisions: string[] = [];
    let prompt = "";
    setRunQuery(((args: { prompt: string; options: any }) =>
      (async function* () {
        prompt = JSON.stringify(args.options.systemPrompt);
        yield { type: "system", subtype: "init", session_id: "s1", uuid: "i1" };
        const ask = async (tool: string, input: Record<string, unknown>) => (await args.options.canUseTool(tool, input, { signal: new AbortController().signal, toolUseID: `${tool}-${decisions.length}` })).behavior as string;
        decisions.push(`push -> ${await ask("Bash", { command: "git push origin main" })}`);
        decisions.push(`write outside -> ${await ask("Write", { file_path: "/etc/forge-yolo-test", content: "x" })}`);
        // the user turns it off while the run is working: the very next risky step waits for them again
        await call("POST", "/chats/c1/yolo", { on: false });
        decisions.push(`push after off -> ${await ask("Bash", { command: "git push origin main" })}`);
        yield { type: "assistant", uuid: "a1", session_id: "s1", parent_tool_use_id: null, message: { content: [{ type: "text", text: "STATUS: done\nPushed." }] } };
        yield { type: "result", subtype: "success", uuid: "r1", session_id: "s1", total_cost_usd: 0.01, result: "done" };
      })()) as never);
    const started = await call("POST", "/runs", { chatId: "c1", botId: "eng", prompt: "push the branch" });
    expect(started.status).toBe(200);
    await until(async () => (await pendingNow()).length === 1, 5000);
    expect(decisions).toEqual(["push -> allow", "write outside -> allow"]);
    await call("POST", `/approvals/${(await pendingNow())[0].id}`, { allow: false });
    await until(() => decisions.length === 3);
    expect(decisions[2]).toBe("push after off -> deny");
    expect(prompt).toContain("YOLO mode is on for this team");
    const logged = (await h.ctx.db.prepare("SELECT detail FROM audit WHERE action = 'exec' AND run_id = ?").bind(started.body.runId).all<{ detail: string }>()).results.map((r) => JSON.parse(r.detail).result);
    expect(logged).toContain("allowed (YOLO mode)");
  });
});
