import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { leadPrompt, runSetup } from "../src/agents.ts";
import { SYSTEM, normalizeStep } from "../src/architect.ts";
import { buildDigest } from "../src/brain.ts";
import { type LaneTransport, type ModelReply, type Msg, appendThread, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { learnedKnowledge } from "../src/prompts.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

let h: Harness;
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};

beforeEach(async () => {
  h = makeHarness({ approvalTimeoutMs: 400 });
  for (const b of [
    { id: "lead", name: "Lead", role: "Coordinates", mode: "fast", machine: "off", webSearch: false },
    { id: "eng", name: "Engineer", role: "Writes code", mode: "fast", machine: "off", webSearch: false },
    { id: "ada", name: "Ada", role: "Answers questions", mode: "fast", machine: "off", webSearch: false },
  ]) {
    await call("PUT", `/bots/${b.id}`, b);
  }
  await call("PUT", "/chats/c1", { id: "c1", title: "Launch", botIds: ["lead", "eng"], leadId: "lead" });
  await call("PUT", "/chats/s1", { id: "s1", title: "Solo", botIds: ["ada"] });
});
afterEach(async () => {
  setLaneTransport(null);
  await h.settle();
});

// ---------- memory: what the team shares, and what each bot keeps ----------

/** A chat model that makes the scripted tool calls, one round each, then says "done". */
function scripted(script: { name: string; input: Record<string, unknown> }[][]) {
  const bodies: Record<string, any>[] = [];
  const transport: LaneTransport = async (_ctx, body, onText): Promise<ModelReply> => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    const uses = script.shift() ?? [];
    if (!uses.length) {
      onText("done");
      return { message: { role: "assistant", content: [{ type: "text", text: "done" }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
    }
    return { message: { role: "assistant", content: uses.map((u, i) => ({ type: "tool_use", id: `toolu_${bodies.length}_${i}`, name: u.name, input: u.input })) } as Msg, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 };
  };
  setLaneTransport(transport);
  return bodies;
}
const results = (b: Record<string, any>) => (b.messages.at(-1).content as { type: string; content?: string; is_error?: boolean }[]).filter((c) => c.type === "tool_result");
const mem = (action: string, path: string, content = "", old = "") => ({ name: "memory", input: { action, path, content, old } });
let n = 0;
async function say(chat: string, text: string, bodies: unknown[], until_: number) {
  expect((await call("POST", `/chats/${chat}/messages`, { clientId: `client-${++n}-${Math.random().toString(36).slice(2)}`, text })).status).toBe(202);
  await until(() => bodies.length >= until_);
  await until(async () => !(await call("GET", "/chats")).body.find((c: any) => c.id === chat).busy);
}

describe("memory: shared by the team, and each bot's own", () => {
  it("lets a bot write the team's shared state, and a teammate read and change it; each bot's own notebook stays its own", async () => {
    // the Lead writes the plan to shared memory and a private note
    let bodies = scripted([[mem("write", "shared/plan.md", "# Plan\n- [ ] price table (Engineer)\n"), mem("write", "mine/notes.md", "The user likes short updates.\n")], []]);
    await say("c1", "plan the launch", bodies, 2);
    expect(results(bodies[1]).map((r) => r.content)).toEqual(["Created shared/plan.md.", "Created mine/notes.md."]);
    expect(h.file("team-c1", "plan.md")).toContain("price table");
    expect(h.file("bot-lead", "notes.md")).toContain("short updates");
    expect(bodies[0].tools.find((t: any) => t.name === "memory").description).toContain("read and written by every bot on this team");

    // the Engineer sees the plan in its notes without asking, ticks it off, and cannot see the Lead's notebook
    bodies = scripted([[mem("edit", "shared/plan.md", "- [x] price table (Engineer)", "- [ ] price table (Engineer)"), mem("read", "mine/notes.md"), mem("list", "")], []]);
    await say("c1", "@Engineer your turn", bodies, 2);
    const notes = JSON.stringify(bodies[0].messages);
    expect(notes).toContain('<memory file=\\"shared/plan.md\\">');
    expect(notes).not.toContain("short updates"); // the Lead's own notebook is not in the Engineer's notes
    const [edited, own, listing] = results(bodies[1]);
    expect(edited.content).toBe("Edited shared/plan.md.");
    expect(own).toMatchObject({ is_error: true, content: expect.stringContaining("There is no mine/notes.md") });
    expect(listing.content).toContain("shared/ (1 file)\n  shared/plan.md");
    expect(listing.content).toContain("mine/ (0 files)");
    expect(h.file("team-c1", "plan.md")).toContain("- [x] price table");

    // every change is in the Learning list and can be undone like any other
    const log = (await call("GET", "/learning")).body;
    expect(log.filter((l: any) => l.store === "team-c1").map((l: any) => [l.path, l.status, l.source])).toEqual([["/plan.md", "applied", "bot"], ["/plan.md", "applied", "bot"]]);
    await call("POST", `/learning/${log[0].id}/undo`);
    expect(h.file("team-c1", "plan.md")).toContain("- [ ] price table");
  });

  it("refuses what it can't do, and says how to do it right", async () => {
    const bodies = scripted([
      [mem("read", "shared/nope.md"), mem("write", "elsewhere/x.md", "x"), mem("write", "mine/../../you/x.md", "x"), mem("edit", "mine/a.md", "b", "a"), mem("write", "mine/key.md", "token = sk-ant-api03-abcdefghijklmnopqrstuv"), mem("delete", "mine/a.md")],
      [mem("write", "shared/plan.md", "team plan")], // a chat with one bot has no shared memory
      [],
    ]);
    await say("s1", "try things", bodies, 3);
    const out = results(bodies[1]).map((r) => r.content);
    expect(out[0]).toContain("Paths start with mine/, user/ (this chat has one bot, so there is no shared/)");
    expect(out[1]).toContain("Paths start with mine/, user/");
    expect(out[2]).toContain("..");
    expect(out[3]).toContain("There is no mine/a.md to edit");
    expect(out[4]).toContain("secret");
    expect(out[5]).toContain("There is no mine/a.md");
    expect(results(bodies[2])[0].content).toContain("there is no shared/");
    expect(bodies[0].tools.find((t: any) => t.name === "memory").description).not.toContain("shared/ is read");
    expect(h.file("bot-ada", "key.md")).toBeUndefined();
  });

  it("names the files that didn't fit in a bot's notes, so they can still be read", async () => {
    for (const [i, name] of ["a", "b", "c"].entries()) await call("PUT", "/chats/c1/memory/file", { scope: "shared", path: `ledger-${name}.md`, content: `# Ledger ${name}\n${"row | source | date\n".repeat(280)}${i}` });
    await call("PUT", "/chats/c1/memory/file", { scope: "shared", path: "charter.md", content: "Work moves Lead -> Engineer -> Lead." });
    const digest = await buildDigest(h.ctx.brain, "lead", "c1");
    expect(digest.memories[0]).toMatchObject({ scope: "shared", path: "/charter.md" }); // the working agreement always comes first
    expect(digest.more.length).toBeGreaterThan(0);
    const note = learnedKnowledge(digest);
    expect(note).toContain("<more_memory_files>");
    expect(note).toMatch(/- shared\/ledger-[abc]\.md \(\d+ bytes\): Ledger [abc]/);
    // and a bot reads one of them on demand
    const bodies = scripted([[mem("read", `shared${digest.more[0].path}`)], []]);
    await say("c1", "check the ledger", bodies, 2);
    expect(results(bodies[1])[0].content).toContain("row | source | date");
  });

  it("shows the user each store, and lets them correct or remove any file", async () => {
    await call("PUT", "/chats/c1/memory/file", { scope: "bot", botId: "eng", path: "lessons.md", content: "- Run the build before saying it works." });
    await call("PUT", "/chats/c1/memory/file", { scope: "user", path: "preferences.md", content: "- Prefers metric units." });
    const view = (await call("GET", "/chats/c1/memory")).body;
    expect(view.scopes.map((s: any) => [s.scope, s.title, s.files.map((f: any) => f.path)])).toEqual([
      ["shared", "Shared by the team", []],
      ["bot", "Lead's own", []],
      ["bot", "Engineer's own", ["/lessons.md"]],
      ["user", "About you", ["/preferences.md"]],
    ]);
    expect((await call("GET", "/chats/c1/memory/file?scope=bot&bot=eng&path=lessons.md")).body.content).toContain("Run the build");
    expect((await call("GET", "/chats/c1/memory/file?scope=bot&bot=ada&path=lessons.md")).status).toBe(400); // not on this team
    expect((await call("PUT", "/chats/s1/memory/file", { scope: "shared", path: "x.md", content: "x" })).status).toBe(400);
    expect((await call("PUT", "/chats/c1/memory/file", { scope: "user", path: "k.md", content: "password: hunter2hunter2" })).status).toBe(400);
    expect((await call("DELETE", "/chats/c1/memory/file?scope=bot&bot=eng&path=lessons.md")).status).toBe(200);
    expect(h.file("bot-eng", "lessons.md")).toBeUndefined();
    expect((await call("GET", "/learning")).body[0]).toMatchObject({ source: "user", action: "delete", status: "applied" });
  });
});

// ---------- the team architect ----------

const LAYOUT = {
  shape: "maker_and_checker",
  shape_name: "One researcher, one checker",
  why: "Prices are costly to get wrong, so a second bot that didn't gather them checks each one.",
  flow: [
    { who: "Researcher", does: "Finds dated prices and logs each with its source", then: "hands the batch to the Checker" },
    { who: "Checker", does: "Opens every source and confirms the number and date", then: "returns failures; passes the rest to the user" },
  ],
  checks: [{ what: "Every price has a source that says that number on that date", by: "Checker", when: "before anything reaches the user" }],
  state: [
    { path: "findings.md", purpose: "Every price found, with source and date", owner: "Price Finder", starts_as: "| item | price | source | date | checked |\n|---|---|---|---|---|" },
    { path: "../escape.md", purpose: "bad", starts_as: "x" },
    { path: "charter.md", purpose: "dup", starts_as: "x" },
  ],
  heartbeat: "off",
  heartbeat_why: "Nothing needs watching between requests.",
  schedules: [
    { title: "Weekly price refresh", cron: "0 9 * * 1", task: "Refresh every price in findings.md that is older than a week." },
    { title: "Broken", cron: "every monday", task: "x" },
  ],
  risks: [{ risk: "Stale prices presented as current", guard: "Every row carries its date; the Checker rejects rows older than the user's window." }],
  alternatives: [{ option: "One bot with a checking skill", tradeoff: "Cheaper, but nobody independent looks at the numbers." }],
  cost: "moderate",
  cost_why: "Two bots, many page reads per request.",
};
const DESIGN = {
  title: "Trade Prices",
  goal: "Keep a dated, sourced price table for the three staples.",
  summary: "The Researcher gathers, the Checker verifies, you get only what passed.",
  kickoff: "Start with rice: find this week's FOB prices.",
  layout: LAYOUT,
  charter: "A price isn't a finding until it is in shared/findings.md with its source and date. The Checker decides what passes.",
  metric: { name: "prices verified this week", unit: "prices", target: 30, direction: "higher" },
  members: [
    { existing_id: null, name: "Researcher", emoji: "🔎", role: "Finds dated prices", instructions: "You own gathering prices.", owns: "Where prices are published and how each source dates them", mode: "build", web_search: true, machine: "off", why: "Someone must gather", lead: true },
    { existing_id: null, name: "Checker", emoji: "✅", role: "Verifies each price against its source", instructions: "You check, you never gather.", owns: "The acceptance criteria", mode: "fast", web_search: true, machine: "off", why: "Independent verification", lead: false },
    { existing_id: "ghost", name: "Ghost", emoji: "👻", role: "", instructions: "", owns: "", mode: "weird", web_search: false, machine: "nope", why: "", lead: true },
  ],
};
const EMPTY = { title: "", goal: "", summary: "", kickoff: "", layout: { ...LAYOUT, flow: [], checks: [], state: [], schedules: [], risks: [], alternatives: [], shape_name: "", why: "" }, charter: "", metric: { name: "", unit: "", target: 0, direction: "higher" }, members: [] };

describe("the team architect", () => {
  it("knows that the layout comes before the bots", () => {
    expect(SYSTEM).toContain("The layout matters more than the bots.");
    expect(SYSTEM).toContain("Split by context, not by job title.");
    expect(SYSTEM).toContain("One owner per stage.");
    expect(SYSTEM).toContain("One writer per file.");
    expect(SYSTEM).toContain("Fewer bots is usually better.");
  });

  it("asks only when the layout depends on it, then designs from the answers, and changes a design when asked", async () => {
    h.messageReplies.push(jsonReply({ kind: "questions", note: "Two things decide the layout.", questions: [{ id: "window", question: "How fresh must a price be?", why: "decides whether a checker re-reads sources", options: ["This week", "This month"] }], design: EMPTY }));
    const asked = (await call("POST", "/architect", { need: "I need dated, sourced commodity prices I can trust for trade decisions." })).body;
    expect(asked).toMatchObject({ kind: "questions", design: null, questions: [{ id: "window", options: ["This week", "This month"] }] });
    const first = h.calls[0].args[0] as any;
    expect(first.model).toMatch(/opus|fable/); // the strongest model: this decision shapes everything after it
    expect(first.messages[0].content).toContain("<existing_bots>");
    expect(first.messages[0].content).toContain("id=lead");
    expect(first.messages[0].content).toContain("Design the team, or ask first");

    h.messageReplies.push(jsonReply({ kind: "design", note: "A maker and a checker.", questions: [], design: DESIGN }));
    const designed = (await call("POST", "/architect", { need: "I need dated, sourced commodity prices I can trust for trade decisions.", turns: [{ step: asked, answers: { window: "This week" } }] })).body;
    const second = h.calls[1].args[0] as any;
    expect(second.messages).toHaveLength(3);
    expect(JSON.parse(second.messages[1].content).kind).toBe("questions");
    expect(second.messages[2].content).toBe("How fresh must a price be?\n-> This week");

    // what comes back is safe to show and to apply
    const d = designed.design;
    expect(designed.kind).toBe("design");
    expect(d.members.map((m: any) => [m.name, m.lead, m.mode, m.machine, m.existingId])).toEqual([["Researcher", true, "build", "off", null], ["Checker", false, "fast", "off", null]]); // the unknown bot with no role is dropped; one lead
    expect(d.layout).toMatchObject({ shape: "maker_and_checker", shapeName: "One researcher, one checker", cost: "moderate", heartbeat: "off" });
    expect(d.layout.state.map((s: any) => s.path)).toEqual(["findings.md"]); // nothing outside the team's memory, and not a second charter
    expect(d.layout.state[0].owner).toBe("Price Finder"); // one writer per shared file
    expect(d.layout.schedules.map((s: any) => s.title)).toEqual(["Weekly price refresh"]); // a schedule that isn't a valid cron line is dropped
    expect(d.metric).toEqual({ name: "prices verified this week", unit: "prices", target: 30, direction: "higher" });

    h.messageReplies.push(jsonReply({ kind: "design", note: "Dropped the checker: cheaper, but nothing independent looks at the numbers.", questions: [], design: { ...DESIGN, members: DESIGN.members.slice(0, 1), layout: { ...LAYOUT, shape: "one_bot", shape_name: "One researcher" } } }));
    const changed = (await call("POST", "/architect", { need: "I need dated, sourced commodity prices I can trust for trade decisions.", turns: [{ step: asked, answers: { window: "This week" } }, { step: designed, message: "make it cheaper" }] })).body;
    const third = h.calls[2].args[0] as any;
    expect(third.messages).toHaveLength(5);
    expect(JSON.parse(third.messages[3].content).design.layout.shape_name).toBe("One researcher, one checker"); // it sees the design it is asked to change
    expect(third.messages[4].content).toBe("Change this design: make it cheaper");
    expect(changed.design.members).toHaveLength(1);
    expect(changed.note).toContain("Dropped the checker");
  });

  it("can be told to design straight away, and stops asking after two rounds of questions", async () => {
    const q = { kind: "questions", note: "?", questions: [{ id: "a", question: "A?", why: "w", options: ["x", "y"] }], design: EMPTY };
    h.messageReplies.push(jsonReply({ kind: "design", note: "", questions: [], design: DESIGN }));
    await call("POST", "/architect", { need: "Track commodity prices for me.", designNow: true });
    expect((h.calls[0].args[0] as any).messages.at(-1).content).toContain("Design it now with what you know");
    h.messageReplies.push(jsonReply({ kind: "design", note: "", questions: [], design: DESIGN }));
    const asked = normalizeStep(q, [], [], undefined);
    await call("POST", "/architect", { need: "Track commodity prices for me.", turns: [{ step: asked, answers: {} }, { step: asked, answers: { a: "x" } }] });
    const last = (h.calls[1].args[0] as any).messages;
    expect(last[2].content).toBe("No preference: use your judgement and design it.");
    expect(last.at(-1).content).toContain("don't ask more questions");
    expect((await call("POST", "/architect", { need: "short" })).status).toBe(400);
  });

  it("builds the team: bots, layout, the working agreement and starting state in shared memory, and only the extras that were ticked", async () => {
    const step = normalizeStep({ kind: "design", note: "", questions: [], design: DESIGN }, [], [], undefined);
    const made = await call("POST", "/architect/apply", { design: step.design, enable: { metric: true, schedules: [0] }, timezone: "UTC" });
    expect(made.status).toBe(201);
    const { chatId, botIds, created, seeded, goalId, schedules, heartbeat } = made.body;
    expect(created).toHaveLength(2);
    expect(seeded).toEqual(["charter.md", "findings.md"]);
    expect(heartbeat).toBe(false); // not ticked, so nothing runs on a clock
    expect(schedules).toHaveLength(1);
    expect(goalId).toBeTruthy();

    const chat = (await call("GET", "/chats")).body.find((c: any) => c.id === chatId);
    expect(chat).toMatchObject({ title: "Trade Prices", leadId: botIds[0], goal: "Keep a dated, sourced price table for the three staples." });
    const store = `team-${chatId.replace(/_/g, "-")}`;
    expect(h.file(store, "charter.md")).toContain("A price isn't a finding until it is in shared/findings.md");
    expect(h.file(store, "findings.md")).toContain("| item | price | source | date | checked |");
    expect((await call("GET", `/goals?chatId=${chatId}`)).body[0]).toMatchObject({ metric: "prices verified this week", target: 30, direction: "up" });

    // every member acts on the working agreement: runs get it in their instructions, chat bots at the top of their notes
    const setup = await runSetup(h.ctx, chatId);
    expect(setup.chat.layout).toMatchObject({ shape: "maker_and_checker", shapeName: "One researcher, one checker" });
    expect(leadPrompt(setup)).toContain("How this team works (its working agreement");
    expect(leadPrompt(setup)).toContain("The Checker decides what passes.");
    expect((await buildDigest(h.ctx.brain, botIds[1], chatId)).memories[0]).toMatchObject({ scope: "shared", path: "/charter.md" });

    // renaming the team from the app doesn't lose its layout
    await call("PUT", `/chats/${chatId}`, { id: chatId, title: "Prices", botIds, leadId: botIds[0] });
    expect((await runSetup(h.ctx, chatId)).chat.layout?.shape).toBe("maker_and_checker");
  });

  it("redesigns a team from the record of how it has been working, and keeps what it already has", async () => {
    // the team's record: the Engineer never spoke, the Lead was rated down and re-asked, a bot reported a problem
    const at = new Date().toISOString();
    await appendThread(h.ctx, "c1", [
      { id: "u1", kind: "user", text: "prices please", at },
      { id: "b1", kind: "bot", botId: "lead", text: "Here are some numbers.", at },
      { id: "b2", kind: "bot", botId: "lead", text: "An answer the user threw away", at },
    ]);
    await h.ctx.db.prepare("UPDATE lane_entries SET cut_at = ? WHERE id = 'b2'").bind(at).run();
    await call("POST", "/feedback", { messageId: "b1", chatId: "c1", botId: "lead", rating: -1 });
    await h.ctx.db.prepare("INSERT INTO problems (id, chat_id, bot, what, status, created_at) VALUES ('p1', 'c1', 'Lead', 'No source gives dated prices', 'open', ?)").bind(at).run();
    await call("PUT", "/chats/c1/memory/file", { scope: "shared", path: "findings.md", content: "| item | price |\n| rice | 500 |" });
    await call("PUT", "/chats/c2", { id: "c2", title: "Other", botIds: ["eng"] }); // the Engineer is also on another team

    h.messageReplies.push(
      jsonReply({
        kind: "design",
        note: "The Lead gathered and judged its own numbers. Added a checker; the Engineer had no part and leaves.",
        questions: [],
        design: {
          ...DESIGN,
          members: [
            { existing_id: "lead", name: "Lead", emoji: "🧭", role: "Coordinates", instructions: "You gather prices and log each with its source and date. You never mark your own rows checked.", owns: "sources", mode: "build", web_search: true, machine: "off", why: "rated down for unsourced numbers", lead: true },
            { existing_id: "eng", name: "Engineer", emoji: "🛠", role: "Writes code", instructions: "Rewrite me", owns: "", mode: "deep", web_search: true, machine: "free", why: "", lead: false },
            DESIGN.members[1],
          ],
        },
      }),
    );
    const step = (await call("POST", "/architect", { need: "The numbers keep being wrong. Fix how this team works.", chatId: "c1" })).body;
    const record = (h.calls[0].args[0] as any).messages[0].content as string;
    expect(record).toContain('<team_record>\nTeam "Launch"');
    expect(record).toContain("- Lead: 1 replies (0 rated up, 1 rated down, 1 thrown away and asked again)");
    expect(record).toContain("- Engineer: said nothing");
    expect(record).toContain("also on 1 other team");
    expect(record).toContain("- Lead: No source gives dated prices");
    expect(record).toContain("findings.md (");
    expect(record).toContain("Redesign this team for what the user needs now.");

    const [lead, eng, checker] = step.design.members;
    expect(lead).toMatchObject({ existingId: "lead", changes: ["instructions", "mode", "webSearch"] });
    expect(eng.changes).toBeUndefined(); // another team relies on it as it is: it isn't touched
    expect(eng).toMatchObject({ mode: "fast", machine: "off", instructions: "" });
    expect(checker).toMatchObject({ existingId: null, name: "Checker" });

    const done = (await call("POST", "/architect/apply", { chatId: "c1", design: { ...step.design, members: [lead, checker] } })).body;
    expect(done).toMatchObject({ chatId: "c1", updated: ["lead"], seeded: ["charter.md"] }); // the findings it already had are left as they are
    expect(done.created).toHaveLength(1);
    expect(h.file("team-c1", "findings.md")).toContain("| rice | 500 |");
    const after = await runSetup(h.ctx, "c1");
    expect(after.chat.botIds).toEqual(["lead", done.created[0]]);
    expect(after.primaryBot).toMatchObject({ id: "lead", mode: "build", webSearch: true, instructions: expect.stringContaining("never mark your own rows checked") });
    expect((await call("GET", "/chats/c1/thread")).body.entries).toHaveLength(2); // the conversation is still there
  });
});
