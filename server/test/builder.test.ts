import { beforeEach, describe, expect, it } from "vitest";
import { MAX_GROUP_BOTS } from "../src/agents.ts";
import { handle } from "../src/index.ts";
import { type Harness, jsonReply, makeHarness, req } from "./helpers.ts";

let h: Harness;
beforeEach(async () => {
  h = makeHarness();
  await handle(req("PUT", "/bots/bot_eng", { id: "bot_eng", name: "Engineer", emoji: "🛠", role: "Writes and tests code", mode: "build", machine: "askRisky" }), h.ctx);
});

const member = (o: Record<string, unknown>) => ({ existing_id: null, name: "X", emoji: "🤖", role: "does x", instructions: "", mode: "build", web_search: false, machine: "off", why: "needed", lead: false, ...o });

describe("team builder", () => {
  it("plans a team that reuses existing bots and drafts new ones, then creates it", async () => {
    h.messageReplies.push(
      jsonReply({
        title: "Launch site",
        goal: "Ship a landing page that converts visitors to the waitlist.",
        summary: "The Engineer builds; a Copywriter writes; a Designer leads.",
        kickoff: "Let's plan the landing page.",
        members: [
          member({ existing_id: "bot_eng", name: "Renamed?", role: "ignored", why: "builds the page", mode: "deep" }),
          member({ name: "Copywriter", emoji: "✍️ extra", role: "Writes the copy", instructions: "You write crisp copy.", web_search: true, why: "words" }),
          member({ name: "Engineer", emoji: "🎨", role: "Designs it", lead: true, why: "visuals" }),
          member({ existing_id: "bot_eng", why: "duplicate" }),
          member({ name: "Empty", role: "" }),
        ],
      }),
    );
    const r = await handle(req("POST", "/builder/plan", { need: "I need a landing page for my app", goal: "Get 500 waitlist signups" }), h.ctx);
    expect(r.status).toBe(200);
    const plan = (await r.json()) as any;
    // the model saw the roster and the request
    const sent = h.calls[0].args[0] as any;
    expect(sent.messages[0].content).toContain("id=bot_eng");
    expect(sent.messages[0].content).toContain("Get 500 waitlist signups");
    expect(sent.output_config.format.type).toBe("json_schema");

    expect(plan.members).toHaveLength(3);
    // a reused bot keeps its own settings, whatever the model wrote
    expect(plan.members[0]).toMatchObject({ existingId: "bot_eng", name: "Engineer", role: "Writes and tests code", mode: "build" });
    expect(plan.members[1]).toMatchObject({ existingId: null, name: "Copywriter", emoji: "✍️", webSearch: true, machine: "off" });
    expect(plan.members[2].name).toBe("Engineer 2"); // no clash with the existing bot
    expect(plan.members.filter((m: any) => m.lead)).toHaveLength(1);
    expect(plan.members[2].lead).toBe(true);

    // the user drops the designer and makes the copywriter lead
    const edited = { title: plan.title, goal: plan.goal, members: [plan.members[0], { ...plan.members[1], lead: true }] };
    const a = (await (await handle(req("POST", "/builder/apply", edited), h.ctx)).json()) as { chatId: string; botIds: string[]; created: string[] };
    expect(a.botIds[0]).toBe("bot_eng");
    expect(a.created).toHaveLength(1);
    const chat = (await (await handle(req("GET", `/chats/${a.chatId}`), h.ctx)).json()) as any;
    expect(chat).toMatchObject({ title: "Launch site", goal: plan.goal, botIds: a.botIds, leadId: a.created[0] });
    const bots = (await (await handle(req("GET", "/bots"), h.ctx)).json()) as any[];
    expect(bots.find((b) => b.id === a.created[0])).toMatchObject({ name: "Copywriter", instructions: "You write crisp copy.", webSearch: true });
    expect(bots.find((b) => b.id === "bot_eng").role).toBe("Writes and tests code"); // never modified
  });

  it("refuses empty requests, unknown bots and oversized teams", async () => {
    expect((await handle(req("POST", "/builder/plan", { need: "hi" }), h.ctx)).status).toBe(400);
    expect((await handle(req("POST", "/builder/apply", { members: [] }), h.ctx)).status).toBe(400);
    expect((await handle(req("POST", "/builder/apply", { members: [{ existingId: "bot_gone" }] }), h.ctx)).status).toBe(400);
    expect((await handle(req("POST", "/builder/apply", { members: Array.from({ length: 6 }, (_, i) => ({ name: `B${i}`, role: "r" })) }), h.ctx)).status).toBe(400);
    expect((await handle(req("POST", "/builder/apply", { members: [{ name: "", role: "r" }] }), h.ctx)).status).toBe(400);
  });

  it("says so when there is no model key", async () => {
    h.ctx.env.ANTHROPIC_API_KEY = "";
    expect((await handle(req("POST", "/builder/plan", { need: "a research team for my thesis" }), h.ctx)).status).toBe(409);
  });
});

describe("the desk team preset", () => {
  it("is offered ready-made, and creating it makes the five desk employees with no model call", async () => {
    h.ctx.env.ANTHROPIC_API_KEY = ""; // a preset needs no model at all
    const list = await handle(req("GET", "/architect/presets"), h.ctx);
    expect(list.status).toBe(200);
    const presets = (await list.json()) as any[];
    const desk = presets.find((p) => p.id === "desk");
    expect(desk).toBeTruthy();
    expect(desk.label).toBeTruthy();
    expect(desk.step.kind).toBe("design");
    const d = desk.step.design;
    expect(d.talk).toBe("lead");
    expect(d.layout.heartbeat).toBe("off");
    expect(d.layout.schedules).toEqual([]);
    expect(d.members.length).toBeLessThanOrEqual(MAX_GROUP_BOTS);
    // the charter carries the desk rules
    for (const rule of [/never write workbooks/i, /change set/i, /citation/i, /maker is never the checker/i, /Documents\//, /delete/i, /ask a person/i, /language/i]) expect(d.charter).toMatch(rule);
    expect(d.charter.length).toBeLessThanOrEqual(3000);

    const r = await handle(req("POST", "/architect/apply", { design: d, enable: { metric: true, heartbeat: true, schedules: [0] }, timezone: "UTC" }), h.ctx);
    expect(r.status).toBe(201);
    const a = (await r.json()) as any;
    expect(a.created).toHaveLength(5);
    expect(a.heartbeat).toBe(false); // the desk has no check-in on a clock, even when ticked
    expect(a.schedules).toEqual([]);
    expect(a.seeded).toContain("charter.md");
    expect(h.calls.filter((c) => c.method === "messages.create")).toHaveLength(0);

    const bots = (await (await handle(req("GET", "/bots"), h.ctx)).json()) as any[];
    const made = a.botIds.map((id: string) => bots.find((b) => b.id === id));
    expect(made.map((b: any) => [b.name, b.mode, b.webSearch])).toEqual([
      ["Desk Manager", "build", false],
      ["Intake Clerk", "build", false],
      ["Bookkeeper", "build", false],
      ["Reconciler", "build", false],
      ["Archivist", "fast", false],
    ]);
    for (const b of made) {
      expect(b.machine).toBe("askRisky"); // inspects read-only copies with Python; anything risky still waits for a person
      expect(b.instructions).toMatch(/\w/);
    }
    const chat = (await (await handle(req("GET", `/chats/${a.chatId}`), h.ctx)).json()) as any;
    expect(chat).toMatchObject({ title: d.title, botIds: a.botIds, leadId: a.botIds[0], talk: "lead" });
    expect(chat.yolo).not.toBe(true);
    expect(chat.layout.heartbeat).toBe("off");
    expect(h.file(`team-${a.chatId.replace(/_/g, "-")}`, "charter.md")).toMatch(/never write workbooks/i);
  });
});
