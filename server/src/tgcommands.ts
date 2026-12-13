import { randomBytes } from "node:crypto";
import { type LaneEntry, appendThread, clearThread, displayText, entrySeq, getEntry, getPage, listPages, loadThread } from "./chatlane.ts";
import type { Ctx } from "./context.ts";
import { exclusive, publish } from "./lanehub.ts";
import { type BotRecord, type ChatRecord, getBot, getChat } from "./db.ts";
import { parseWhen, userTimeZone } from "./routines.ts";
import { type Button, esc, mdToHtml, tg, tgUpload } from "./tgapi.ts";
import { type Incoming, type Link, abortLane, cb, kvDel, kvGet, kvSet, laneMessage, ownerId, send, setLink } from "./telegram.ts";

/**
 * Telegram commands: everything the app does, as /commands, buttons and short wizards.
 * They call the same HTTP routes the app calls (in-process), so behavior and checks are identical.
 */

const MAX_TEAM = 5;

type Call = (method: string, path: string, body?: unknown) => Promise<any>;

function caller(io: Incoming): Call {
  return async (method, path, body) => {
    const r = await io.api(method, path, body);
    const ct = r.headers.get("content-type") ?? "";
    const d = ct.includes("json") ? ((await r.json().catch(() => ({}))) as Record<string, any>) : await r.text();
    if (!r.ok) throw new Error((d as Record<string, any>)?.error ?? `HTTP ${r.status}`);
    return d;
  };
}

async function allBots(ctx: Ctx): Promise<BotRecord[]> {
  return (await ctx.db.prepare("SELECT json FROM bots ORDER BY updated_at").all<{ json: string }>()).results.map((r) => JSON.parse(r.json) as BotRecord);
}

async function findBot(ctx: Ctx, name: string): Promise<BotRecord | null> {
  const n = name.trim().replace(/^@/, "").toLowerCase();
  if (!n) return null;
  const bots = await allBots(ctx);
  return bots.find((b) => b.name.toLowerCase() === n) ?? bots.find((b) => b.name.toLowerCase().startsWith(n)) ?? null;
}

function botLine(b: BotRecord): string {
  return `${b.emoji || "🤖"} <b>${esc(b.name)}</b>: ${esc(b.role)} <i>(${b.mode ?? "build"}${b.machine === "off" ? ", no machine" : ""})</i>`;
}

async function chatOf(ctx: Ctx, link: Link): Promise<ChatRecord> {
  const c = (await getChat(ctx.db, link.chat_id))?.chat;
  if (!c) throw new Error("this chat's team is gone from the server; run /team again");
  return c;
}

/** Commands that act on "this chat" need a linked chat. */
async function need(io: Incoming): Promise<Link | null> {
  if (io.link) return io.link;
  await io.reply(io.isGroup ? "This group isn't a Forge team yet. Run /team first." : "Pick a bot to talk to first: /use <name> (or /newbot).");
  return null;
}

function dollars(n: number | null | undefined): string {
  return n == null ? "–" : `$${n.toFixed(2)}`;
}

const STATUS_ICON: Record<string, string> = { running: "🟢", queued: "⏳", waiting: "✋", done: "✅", failed: "❌", budget: "💸", stopped: "⏹", limit: "🔁", paused: "⏸" };

// ---------- the private chat's bot ----------

/** Point the private chat at one bot (a solo chat for it, created on first use). */
export async function useBot(io: Incoming, botId: string, quiet = false): Promise<Link> {
  const bot = (await getBot(io.ctx.db, botId))?.bot;
  if (!bot) throw new Error("no such bot");
  const id = `tg_solo_${botId}`.slice(0, 64);
  if (!(await getChat(io.ctx.db, id))) await caller(io)("PUT", `/chats/${id}`, { id, title: bot.name, botIds: [botId] });
  await setLink(io.ctx, io.tgChat, id, "private", bot.name);
  const link: Link = { tg_chat_id: io.tgChat, chat_id: id, kind: "private", title: bot.name };
  io.link = link;
  if (!quiet) await io.reply(`You're talking to ${botLine(bot)}. Just write.`);
  return link;
}

// ---------- the /newbot wizard ----------

interface Wizard {
  kind: "newbot";
  step: "name" | "emoji" | "role" | "mode" | "personality" | "machine" | "web";
  draft: Partial<BotRecord>;
}

const EMOJIS = ["🛠", "🎨", "🔎", "📈", "🧪", "✍️", "🧠", "🚀"];

async function wizardPrompt(io: Incoming, w: Wizard): Promise<void> {
  const v = async (value: string) => cb(io.ctx, { a: "wiz", v: value });
  switch (w.step) {
    case "name":
      await io.reply("🤖 <b>New bot.</b> What's its name? (one word works best, like <i>Engineer</i> or <i>Maya</i>; /cancel to stop)");
      return;
    case "emoji":
      await io.reply(`Pick an emoji for <b>${esc(w.draft.name!)}</b>, or send your own:`, { buttons: [await Promise.all(EMOJIS.slice(0, 4).map(async (e) => ({ text: e, data: await v(e) }))), await Promise.all(EMOJIS.slice(4).map(async (e) => ({ text: e, data: await v(e) })))] });
      return;
    case "role":
      await io.reply(`What's ${esc(w.draft.name!)}'s job, in one line? (e.g. <i>Backend engineer: APIs, databases, tests</i>)`);
      return;
    case "mode":
      await io.reply("How should it think?", {
        buttons: [[{ text: "⚡ Fast", data: await v("fast") }, { text: "🔨 Build", data: await v("build") }, { text: "🧠 Deep", data: await v("deep") }]],
      });
      return;
    case "personality":
      await io.reply("Any personality or standing instructions? (tone, rules, what to focus on). Send them, or skip.", { buttons: [[{ text: "Skip", data: await v("") }]] });
      return;
    case "machine":
      await io.reply("What may it do on the team's Linux machine?", {
        buttons: [
          [{ text: "Ask me for risky commands", data: await v("askRisky") }],
          [{ text: "Run freely", data: await v("free") }, { text: "Ask before every command", data: await v("askAlways") }],
          [{ text: "No machine access", data: await v("off") }],
        ],
      });
      return;
    case "web":
      await io.reply("Can it search the web?", { buttons: [[{ text: "Yes", data: await v("yes") }, { text: "No", data: await v("no") }]] });
      return;
  }
}

async function wizardAdvance(io: Incoming, w: Wizard, value: string): Promise<void> {
  const ctx = io.ctx;
  switch (w.step) {
    case "name": {
      const name = value.trim().replace(/^@/, "");
      if (!name || name.length > 30 || /[\n@]/.test(name)) return void (await io.reply("A short name, please (up to 30 characters)."));
      if (await findBot(ctx, name).then((b) => b?.name.toLowerCase() === name.toLowerCase())) return void (await io.reply("You already have a bot with that name. Another one?"));
      w.draft.name = name;
      w.step = "emoji";
      break;
    }
    case "emoji":
      w.draft.emoji = value.trim().slice(0, 8) || "🤖";
      w.step = "role";
      break;
    case "role":
      if (!value.trim()) return void (await io.reply("One line about its job, please."));
      w.draft.role = value.trim().slice(0, 300);
      w.step = "mode";
      break;
    case "mode":
      if (!["fast", "build", "deep"].includes(value)) return void (await wizardPrompt(io, w));
      w.draft.mode = value as BotRecord["mode"];
      w.step = "personality";
      break;
    case "personality":
      w.draft.instructions = value.trim().slice(0, 4000);
      w.step = "machine";
      break;
    case "machine":
      if (!["askRisky", "free", "askAlways", "off"].includes(value)) return void (await wizardPrompt(io, w));
      w.draft.machine = value as BotRecord["machine"];
      w.step = "web";
      break;
    case "web": {
      w.draft.webSearch = value !== "no";
      const bot: BotRecord = { id: `bot_${randomBytes(8).toString("hex")}`, name: w.draft.name!, emoji: w.draft.emoji, role: w.draft.role!, instructions: w.draft.instructions, mode: w.draft.mode, machine: w.draft.machine, webSearch: w.draft.webSearch, learning: { memory: "auto", skills: "ask" } };
      await caller(io)("PUT", `/bots/${bot.id}`, bot);
      await kvDel(ctx, `tg:wiz:${io.tgChat}`);
      await io.reply(`✅ Created ${botLine(bot)}`);
      if (io.isGroup && io.link) {
        const chat = await chatOf(ctx, io.link);
        if (chat.botIds.length < MAX_TEAM) await io.reply(`Add ${esc(bot.name)} to this team?`, { buttons: [[{ text: `➕ Add ${bot.name}`, data: await cb(ctx, { a: "addbot", bot: bot.id }) }]] });
      } else if (!io.isGroup && !io.link) await useBot(io, bot.id);
      else if (!io.isGroup) await io.reply(`Talk to it here with /use ${esc(bot.name)}, or add it to a group team with /addbot.`);
      return;
    }
  }
  await kvSet(ctx, `tg:wiz:${io.tgChat}`, JSON.stringify(w));
  await wizardPrompt(io, w);
}

/** A message while a wizard waits for an answer. Returns true if the wizard took it. */
export async function wizardStep(io: Incoming, text: string): Promise<boolean> {
  const raw = await kvGet(io.ctx, `tg:wiz:${io.tgChat}`);
  if (!raw) return false;
  await wizardAdvance(io, JSON.parse(raw) as Wizard, text);
  return true;
}

// ---------- commands ----------

const HELP = `<b>Forge in Telegram</b>
Write normally to talk to your bots. In a team, the Lead answers; <code>@Name</code> asks one bot, <code>@everyone</code> asks all.

<b>Bots and teams</b>
/newbot · /bots · /editbot <i>name field value</i>
/team <i>[names]</i> (in a group) · /addbot · /removebot · /lead
/use <i>name</i> (private chat) · /goal <i>text</i> · /repo <i>url</i>

<b>Work</b>
/run <i>task</i>: a background run on the team machine
/loop <i>goal</i> [loops 10] [$5]: Loop mode
/runs · /stop · /status
/tasks: the team's task board (start, done, cancel, reopen, add)
Reply to a ☁️ message to steer that run.

<b>Always on</b>
/heartbeat [off|30m|1h|4h] [8-22] · /checklist [text]
/schedule <i>when</i> | <i>task</i> · /schedules
/trigger <i>name</i> [github] | <i>task</i> · /triggers
/goals · /newgoal <i>title</i> | <i>metric</i> | <i>target</i> [| lower]
/todo: what this chat still owes you · /todo add <i>text</i> · /todo done <i>3</i> · /todo drop <i>3</i>

<b>Learning</b>
/learning · /memory · /wrapup
Reply to a bot's message with /teach <i>better answer</i>.
/skills · /install <i>GitHub link</i> [skill names] · /practice · /problems

<b>Library and machine</b>
/pages · /page <i>title</i>
/sh <i>command</i> · /files [path] · /cat <i>path</i> · /preview <i>port</i> · /restart

<b>Safety</b>
/yolo [on|off]: this team stops asking you before it acts
/spend · /limits [daily 20] [hourly 5] [concurrent 2] · /stopall · /resume · /audit · /provider
/retry: answer your last message again · /edit <i>new text</i>: replace your last message and ask again
/clear: start this chat's conversation fresh (memory stays)`;

export async function runCommand(io: Incoming, name: string, args: string): Promise<void> {
  const ctx = io.ctx;
  const call = caller(io);
  switch (name) {
    case "start":
    case "help":
      await io.reply(HELP);
      return;

    case "cancel":
      await kvDel(ctx, `tg:wiz:${io.tgChat}`);
      await io.reply("Cancelled.");
      return;

    // ---- bots ----
    case "newbot": {
      const w: Wizard = { kind: "newbot", step: "name", draft: {} };
      if (args) return void (await wizardAdvance(io, w, args));
      await kvSet(ctx, `tg:wiz:${io.tgChat}`, JSON.stringify(w));
      await wizardPrompt(io, w);
      return;
    }
    case "bots": {
      const bots = await allBots(ctx);
      if (!bots.length) return void (await io.reply("No bots yet. Create one with /newbot."));
      const members = io.link ? (await chatOf(ctx, io.link)).botIds : [];
      await io.reply(bots.map((b) => `${members.includes(b.id) ? "• " : "  "}${botLine(b)}`).join("\n") + (members.length ? "\n\n• in this chat" : ""));
      return;
    }
    case "editbot": {
      const [who, field, ...rest] = args.split(/\s+/);
      const bot = who ? await findBot(ctx, who) : null;
      if (!bot) return void (await io.reply("Usage: /editbot <i>name</i> <i>field</i> <i>value</i>\nFields: name, emoji, role, mode (fast|build|deep), personality, machine (risky|free|always|off), web (on|off)"));
      const value = rest.join(" ").trim();
      if (!field) {
        await io.reply(`${botLine(bot)}\n<b>Personality:</b> ${esc(bot.instructions || "(none)")}\n<b>Machine:</b> ${bot.machine ?? "askRisky"} · <b>Web:</b> ${bot.webSearch === false ? "off" : "on"}`);
        return;
      }
      const next: BotRecord = { ...bot };
      switch (field.toLowerCase()) {
        case "name":
          if (!value) throw new Error("give the new name");
          next.name = value.slice(0, 30);
          break;
        case "emoji":
          next.emoji = value.slice(0, 8) || "🤖";
          break;
        case "role":
          if (!value) throw new Error("give the new role");
          next.role = value.slice(0, 300);
          break;
        case "mode":
          if (!["fast", "build", "deep"].includes(value)) throw new Error("mode is fast, build or deep");
          next.mode = value as BotRecord["mode"];
          break;
        case "personality":
        case "instructions":
          next.instructions = value.slice(0, 4000);
          break;
        case "machine": {
          const m = ({ risky: "askRisky", askrisky: "askRisky", free: "free", always: "askAlways", askalways: "askAlways", off: "off", none: "off" } as Record<string, BotRecord["machine"]>)[value.toLowerCase()];
          if (!m) throw new Error("machine is risky, free, always or off");
          next.machine = m;
          break;
        }
        case "web":
          next.webSearch = !/^(off|no|false)$/i.test(value);
          break;
        default:
          throw new Error("fields: name, emoji, role, mode, personality, machine, web");
      }
      await call("PUT", `/bots/${bot.id}`, next);
      await io.reply(`✅ Updated ${botLine(next)}`);
      return;
    }
    case "use": {
      if (io.isGroup) return void (await io.reply("In a group, everyone on the team is here: use @Name to ask one bot."));
      const bot = await findBot(ctx, args);
      if (!bot) {
        const bots = await allBots(ctx);
        if (!bots.length) return void (await io.reply("No bots yet. Create one with /newbot."));
        const rows: Button[][] = [];
        for (const b of bots.slice(0, 12)) rows.push([{ text: `${b.emoji || "🤖"} ${b.name}`, data: await cb(ctx, { a: "use", bot: b.id }) }]);
        return void (await io.reply("Who do you want to talk to?", { buttons: rows }));
      }
      await useBot(io, bot.id);
      return;
    }

    // ---- teams ----
    case "team": {
      if (!io.isGroup) return void (await io.reply("Teams live in groups: create a Telegram group, add me, and run /team there. Here you talk to one bot (/use)."));
      const bots = await allBots(ctx);
      if (!bots.length) return void (await io.reply("Create a bot first with /newbot (you can do it right here)."));
      if (io.link && !args) {
        const chat = await chatOf(ctx, io.link);
        const lines: string[] = [];
        for (const id of chat.botIds) {
          const b = (await getBot(ctx.db, id))?.bot;
          if (b) lines.push(`${id === (chat.leadId ?? chat.botIds[0]) ? "⭐ " : ""}${botLine(b)}`);
        }
        return void (await io.reply(`<b>${esc(chat.title)}</b>\n${lines.join("\n")}${chat.goal ? `\n\n🎯 ${esc(chat.goal)}` : ""}\n\nChange it with /addbot, /removebot, /lead.`));
      }
      let chosen = bots;
      if (args) {
        chosen = [];
        for (const n of args.split(/[,\s]+/).filter(Boolean)) {
          const b = await findBot(ctx, n);
          if (!b) throw new Error(`no bot named ${n}`);
          if (!chosen.includes(b)) chosen.push(b);
        }
      }
      chosen = chosen.slice(0, MAX_TEAM);
      const id = io.link?.chat_id ?? `tg_${randomBytes(8).toString("hex")}`;
      const title = io.msg.chat.title ?? "Team";
      await call("PUT", `/chats/${id}`, { id, title, botIds: chosen.map((b) => b.id), leadId: chosen[0].id });
      await setLink(ctx, io.tgChat, id, "group", title);
      await io.reply(`✅ <b>${esc(title)}</b> is a Forge team:\n${chosen.map((b, i) => `${i === 0 ? "⭐ " : ""}${botLine(b)}`).join("\n")}\n\nWrite normally and the Lead (⭐) answers; <code>@Name</code> asks one bot, <code>@everyone</code> asks all. Bots hand work to each other.${bots.length > MAX_TEAM && !args ? `\n(Teams have up to ${MAX_TEAM} bots.)` : ""}`);
      return;
    }
    case "addbot":
    case "removebot":
    case "lead": {
      const link = await need(io);
      if (!link) return;
      const bot = await findBot(ctx, args);
      if (!bot) return void (await io.reply(`Usage: /${name} <i>bot name</i>`));
      await changeTeam(io, link, name, bot);
      return;
    }
    case "goal": {
      const link = await need(io);
      if (!link) return;
      const chat = await chatOf(ctx, link);
      if (!args) return void (await io.reply(chat.goal ? `🎯 ${esc(chat.goal)}\n\n/goal clear removes it.` : "No locked goal. /goal <i>outcome</i> sets one: every bot works toward it."));
      const goal = /^clear$/i.test(args) ? undefined : args.slice(0, 500);
      await call("PUT", `/chats/${chat.id}`, { ...chat, goal });
      if (goal) await exclusive(ctx, chat.id, () => appendThread(ctx, chat.id, [{ id: `goal-${Date.now()}`, kind: "goal", text: goal, at: new Date().toISOString() }]));
      await io.reply(goal ? `🎯 Goal locked: ${esc(goal)}` : "Goal cleared.");
      return;
    }
    case "repo": {
      const link = await need(io);
      if (!link) return;
      const chat = await chatOf(ctx, link);
      if (!args) return void (await io.reply(chat.repo?.url ? `Repo: ${esc(chat.repo.url)}\n/repo clear removes it.` : "No repo. /repo <i>https://github.com/owner/repo</i> clones it into /workspace/repo; bots work on forge/ branches."));
      const repo = /^clear$/i.test(args) ? undefined : { url: args.trim() };
      if (repo && !/^https:\/\/[\w.-]+\/[\w./-]+$/.test(repo.url)) throw new Error("give an https URL of a git repository");
      await call("PUT", `/chats/${chat.id}`, { ...chat, repo });
      await io.reply(repo ? `✅ Repo set: ${esc(repo.url)}` : "Repo removed.");
      return;
    }

    // ---- work ----
    case "run": {
      const link = await need(io);
      if (!link) return;
      if (!args) return void (await io.reply("Usage: /run <i>what to do</i>. It runs on the team machine; results arrive here."));
      const r = await call("POST", "/runs", { chatId: link.chat_id, prompt: args });
      await io.reply(`☁️ Started${r.status === "queued" ? " (queued)" : ""}: <i>${esc(args.split("\n")[0].slice(0, 120))}</i>\nReply to this message to steer it. /stop stops it.`, { map: { chatId: link.chat_id, runId: r.runId } });
      return;
    }
    case "loop": {
      const link = await need(io);
      if (!link) return;
      let goal = args;
      const loops = /\bloops?\s+(\d+)\b/i.exec(goal);
      const budget = /\$\s?(\d+(?:\.\d+)?)/.exec(goal);
      goal = goal.replace(/\bloops?\s+\d+\b/i, "").replace(/\$\s?\d+(?:\.\d+)?/, "").trim();
      if (!goal) return void (await io.reply("Usage: /loop <i>goal</i> [loops 10] [$5]. A Master drives the team in loops until every check passes."));
      const r = await call("POST", "/loops", { chatId: link.chat_id, goal, maxLoops: loops ? Number(loops[1]) : undefined, budgetUsd: budget ? Number(budget[1]) : undefined });
      await io.reply(`🔁 Loop started: <i>${esc(goal.slice(0, 200))}</i>\nYou'll get the plan and a review after each loop. Reply to steer; /stop stops it.`, { map: { chatId: link.chat_id, runId: r.runId ?? r.id } });
      return;
    }
    case "runs": {
      const link = await need(io);
      if (!link) return;
      const rows = ((await call("GET", `/runs?chat=${encodeURIComponent(link.chat_id)}`)) as { id: string; status: string; title: string | null; cost_usd: number; kind: string }[]).slice(0, 8);
      if (!rows.length) return void (await io.reply("No runs in this chat yet. /run <i>task</i> starts one."));
      const buttons: Button[][] = [];
      for (const r of rows.filter((x) => ["running", "queued", "waiting"].includes(x.status))) buttons.push([{ text: `⏹ Stop: ${(r.title ?? r.id).slice(0, 40)}`, data: await cb(ctx, { a: "stoprun", run: r.id }) }]);
      await io.reply(rows.map((r) => `${STATUS_ICON[r.status] ?? "•"} ${r.kind === "loop" ? "🔁 " : ""}${esc((r.title ?? "run").slice(0, 70))} <i>${dollars(r.cost_usd)}</i>`).join("\n"), { buttons });
      return;
    }
    case "stop": {
      const link = await need(io);
      if (!link) return;
      const chatTurn = abortLane(ctx, link.chat_id);
      const rows = (await call("GET", `/runs?chat=${encodeURIComponent(link.chat_id)}`)) as { id: string; status: string }[];
      let n = 0;
      for (const r of rows.filter((x) => ["running", "queued", "waiting"].includes(x.status))) {
        await call("POST", `/runs/${r.id}/stop`).catch(() => undefined);
        n++;
      }
      await io.reply(chatTurn || n ? `⏹ Stopped${chatTurn ? " the reply in progress" : ""}${chatTurn && n ? " and" : ""}${n ? ` ${n} run${n === 1 ? "" : "s"}` : ""}.` : "Nothing is running here.");
      return;
    }
    case "status": {
      const h = await call("GET", "/health");
      const runs = io.link ? ((await call("GET", `/runs?chat=${encodeURIComponent(io.link.chat_id)}`)) as { status: string }[]).filter((r) => ["running", "queued", "waiting"].includes(r.status)).length : 0;
      const s = h.spend;
      await io.reply(
        [
          h.halted ? "🛑 <b>Stopped</b> (kill switch on: /resume)" : "🟢 <b>Running</b>",
          `Model: ${h.apiKey ? `${esc(h.provider.kind)} @ ${esc(h.provider.host)}` : "⚠️ no API key yet"}${h.subscription ? " + Claude subscription" : ""}`,
          `Spend: ${dollars(s.hourUsd)} this hour / ${dollars(s.limits.hourlyUsd)}, ${dollars(s.dayUsd)} today / ${dollars(s.limits.dailyUsd)}`,
          `Machine: ${esc(h.machine.runtime)}${h.machine.ok ? "" : " (not ready)"}`,
          io.link ? `Active runs here: ${runs}` : "",
        ]
          .filter(Boolean)
          .join("\n"),
      );
      return;
    }

    // ---- always on ----
    case "heartbeat": {
      const link = await need(io);
      if (!link) return;
      if (!args) {
        const hb = await call("GET", `/chats/${link.chat_id}/heartbeat`);
        const buttons: Button[][] = [await Promise.all(["off", "30m", "1h", "4h"].map(async (e) => ({ text: e === hb.every ? `• ${e}` : e, data: await cb(ctx, { a: "hb", chat: link.chat_id, every: e }) })))];
        await io.reply(`💓 Heartbeat: <b>${esc(hb.every)}</b>${hb.activeStart != null ? ` (${hb.activeStart}:00–${hb.activeEnd}:00)` : ""}${hb.lastRun ? `\nLast beat: ${hb.lastRun.quiet ? "all clear" : esc(hb.lastRun.status)}` : ""}\n\nOn each beat the bots work through the checklist (/checklist) and stay quiet when nothing needs doing.`, { buttons });
        return;
      }
      const [every, hours] = args.split(/\s+/);
      if (!["off", "30m", "1h", "4h"].includes(every)) throw new Error("heartbeat is off, 30m, 1h or 4h (optionally hours like 8-22)");
      const hm = hours ? /^(\d{1,2})-(\d{1,2})$/.exec(hours) : null;
      const hb = await call("PUT", `/chats/${link.chat_id}/heartbeat`, { every, activeStart: hm ? Number(hm[1]) : null, activeEnd: hm ? Number(hm[2]) : null, timezone: await userTimeZone(ctx) });
      await io.reply(hb.every === "off" ? "💓 Heartbeat off." : `💓 Heartbeat every ${esc(hb.every)}${hm ? `, ${hm[1]}:00–${hm[2]}:00` : ""}.`);
      return;
    }
    case "checklist": {
      const link = await need(io);
      if (!link) return;
      if (!args) {
        const r = await call("GET", `/chats/${link.chat_id}/heartbeat/checklist`);
        return void (await io.reply(`<b>HEARTBEAT.md</b>\n<pre>${esc(String(r.content).slice(0, 3500))}</pre>\n/checklist <i>new content</i> replaces it.`));
      }
      await call("PUT", `/chats/${link.chat_id}/heartbeat/checklist`, { content: args });
      await io.reply("✅ Checklist saved.");
      return;
    }
    case "schedule": {
      const link = await need(io);
      if (!link) return;
      const [when, ...rest] = args.split("|");
      const prompt = rest.join("|").trim();
      if (!when?.trim() || !prompt) return void (await io.reply("Usage: /schedule <i>when</i> | <i>task</i>\nWhen: <code>in 2 hours</code>, <code>2026-12-24T09:00</code>, or cron like <code>0 9 * * 1-5</code> (weekdays 9:00)."));
      const w = parseWhen(when.trim());
      const r = await call("POST", "/routines", { chatId: link.chat_id, name: prompt.split("\n")[0].slice(0, 60), cron: w.cron, runAt: w.runAt, timezone: await userTimeZone(ctx), prompt });
      await io.reply(`⏰ Scheduled: <i>${esc(prompt.slice(0, 120))}</i>${r.upcoming?.[0] ? `\nNext: ${esc(r.upcoming[0])}` : w.runAt ? `\nAt: ${esc(w.runAt)}` : ""}`);
      return;
    }
    case "schedules": {
      const link = await need(io);
      if (!link) return;
      const rows = (await call("GET", `/routines?chatId=${encodeURIComponent(link.chat_id)}`)) as { id: string; name: string; cron: string | null; run_at: string | null; created_by: string; paused: number }[];
      if (!rows.length) return void (await io.reply("Nothing scheduled here. /schedule <i>when</i> | <i>task</i>"));
      for (const r of rows.slice(0, 10)) {
        await io.reply(`${r.paused ? "⏸" : "⏰"} <b>${esc(r.name)}</b> <i>${esc(r.run_at ?? r.cron ?? "")}${r.created_by !== "user" ? ` · by ${esc(r.created_by === "agent" ? "a bot" : r.created_by)}` : ""}</i>`, {
          buttons: [[{ text: "▶️ Run now", data: await cb(ctx, { a: "routine", id: r.id, op: "run" }) }, { text: r.paused ? "Resume" : "Pause", data: await cb(ctx, { a: "routine", id: r.id, op: r.paused ? "resume" : "pause" }) }, { text: "🗑", data: await cb(ctx, { a: "routine", id: r.id, op: "delete" }) }]],
          silent: true,
        });
      }
      return;
    }
    case "trigger": {
      const link = await need(io);
      if (!link) return;
      const [head, ...rest] = args.split("|");
      const prompt = rest.join("|").trim();
      const words = (head ?? "").trim().split(/\s+/).filter(Boolean);
      const github = words.at(-1)?.toLowerCase() === "github";
      const tname = (github ? words.slice(0, -1) : words).join(" ");
      if (!tname || !prompt) return void (await io.reply("Usage: /trigger <i>name</i> [github] | <i>what to do when it fires</i>\nYou get a URL to point a webhook at (GitHub, Stripe, monitoring…)."));
      const r = await call("POST", "/triggers", { chatId: link.chat_id, name: tname, kind: github ? "github" : "generic", prompt });
      const owner = await ownerId(ctx);
      const secretMsg = `🔑 Trigger <b>${esc(tname)}</b>\nURL: <code>${esc(r.trigger.url)}</code>\n${github ? "Secret (GitHub webhook secret, content type application/json)" : "Key (send it as the X-Forge-Key header)"}: <code>${esc(r.secret)}</code>\nShown once. /triggers to manage.`;
      if (io.isGroup && owner) {
        await send(ctx, owner, secretMsg);
        await io.reply(`✅ Trigger <b>${esc(tname)}</b> created. I sent you its URL and secret privately.`);
      } else await io.reply(secretMsg);
      return;
    }
    case "triggers": {
      const link = await need(io);
      if (!link) return;
      const rows = ((await call("GET", "/triggers")) as { id: string; chat_id: string; name: string; kind: string; enabled: number; fired: number }[]).filter((t) => t.chat_id === link.chat_id);
      if (!rows.length) return void (await io.reply("No triggers here. /trigger <i>name</i> | <i>task</i>"));
      for (const t of rows) {
        await io.reply(`${t.enabled ? "⚡" : "⏸"} <b>${esc(t.name)}</b> <i>${esc(t.kind)} · fired ${t.fired}×</i>`, {
          buttons: [[{ text: "🧪 Test", data: await cb(ctx, { a: "trigger", id: t.id, op: "test" }) }, { text: t.enabled ? "Pause" : "Resume", data: await cb(ctx, { a: "trigger", id: t.id, op: t.enabled ? "pause" : "resume" }) }, { text: "🗑", data: await cb(ctx, { a: "trigger", id: t.id, op: "delete" }) }]],
          silent: true,
        });
      }
      return;
    }
    case "goals": {
      const link = await need(io);
      if (!link) return;
      const goals = (await call("GET", `/goals?chatId=${encodeURIComponent(link.chat_id)}`)) as { id: string; title: string; metric: string; unit: string | null; value: number | null; target: number | null; direction: string; status: string; history: { at: string; value: number; evidence: string }[] }[];
      if (!goals.length) return void (await io.reply("No standing goals. /newgoal <i>title</i> | <i>metric</i> | <i>target</i> [| lower]"));
      for (const g of goals) {
        const fmt = (v: number | null) => (v == null ? "not measured" : `${v}${g.unit ? ` ${g.unit}` : ""}`);
        const last = g.history[0];
        await io.reply(`${g.status === "met" ? "🎯" : g.status === "paused" ? "⏸" : "📈"} <b>${esc(g.title)}</b>\n${esc(g.metric)}: ${esc(fmt(g.value))}${g.target != null ? ` (target ${esc(fmt(g.target))}, ${g.direction === "down" ? "lower" : "higher"} is better)` : ""}${last ? `\n<i>${esc(last.evidence.slice(0, 200))}</i>` : ""}`, {
          buttons: [[{ text: "▶️ Review now", data: await cb(ctx, { a: "goal", id: g.id, op: "review" }) }, { text: g.status === "paused" ? "Resume" : "Pause", data: await cb(ctx, { a: "goal", id: g.id, op: g.status === "paused" ? "active" : "paused" }) }, { text: "Archive", data: await cb(ctx, { a: "goal", id: g.id, op: "archived" }) }]],
          silent: true,
        });
      }
      return;
    }
    case "newgoal": {
      const link = await need(io);
      if (!link) return;
      const [title, metric, target, dir] = args.split("|").map((s) => s.trim());
      if (!title || !metric) return void (await io.reply("Usage: /newgoal <i>title</i> | <i>metric</i> | <i>target</i> [| lower]\ne.g. /newgoal Faster site | p95 load time in ms | 800 | lower"));
      const unitMatch = /\bin\s+(\w+)\s*$/i.exec(metric);
      const g = await call("POST", "/goals", { chatId: link.chat_id, title, metric, unit: unitMatch?.[1], target: target ? Number(target.replace(/[^\d.-]/g, "")) : undefined, direction: /lower|down|less/i.test(dir ?? "") ? "down" : "up", timezone: await userTimeZone(ctx) });
      await io.reply(`📈 Goal set: <b>${esc(g.title)}</b>. Every bot here sees it; a review runs Mondays at 9:00 (▶️ Review now in /goals).`);
      return;
    }

    // ---- learning ----
    case "learning": {
      const pending = (await call("GET", "/learning?status=pending")) as { id: string; kind: string; store: string; path: string; reason: string | null; source: string }[];
      const recent = ((await call("GET", "/learning")) as { id: string; kind: string; store: string; path: string; status: string; source: string }[]).filter((r) => r.status === "applied").slice(0, 8);
      if (!pending.length && !recent.length) return void (await io.reply("Nothing learned yet. Bots save memories as they work; /wrapup asks the Coach to review this chat."));
      for (const p of pending.slice(0, 8)) {
        await io.reply(`🧠 Proposed ${p.kind}: <code>${esc(`${p.store}${p.path}`)}</code>${p.reason ? `\n<i>${esc(p.reason)}</i>` : ""}`, {
          buttons: [[{ text: "✅ Approve", data: await cb(ctx, { a: "learn", id: p.id, op: "approve" }) }, { text: "✖️ Reject", data: await cb(ctx, { a: "learn", id: p.id, op: "reject" }) }]],
          silent: true,
        });
      }
      if (recent.length) {
        const buttons: Button[][] = [];
        for (const r of recent.slice(0, 5)) buttons.push([{ text: `↩️ Undo ${r.store}${r.path}`.slice(0, 60), data: await cb(ctx, { a: "learn", id: r.id, op: "undo" }) }]);
        await io.reply(`<b>Recently learned</b>\n${recent.map((r) => `• ${esc(`${r.store}${r.path}`)} <i>(${esc(r.source)})</i>`).join("\n")}`, { buttons });
      }
      return;
    }
    case "skills": {
      const skills = (await call("GET", "/skills")) as { name: string; description: string; origin: string; uses: number; ups: number; downs: number; hasScripts: boolean; hasServer: boolean }[];
      if (!skills.length) return void (await io.reply("No skills yet. Bots write them as they work, and /install <i>GitHub link</i> adds ready-made ones."));
      const lines = skills.slice(0, 40).map((s) => {
        const marks = [s.origin === "pack" ? "installed" : "learned", s.hasServer ? "tools" : s.hasScripts ? "scripts" : "", s.uses ? `used ${s.uses}×` : "", s.ups + s.downs ? `${s.ups}👍 ${s.downs}👎` : ""].filter(Boolean).join(", ");
        return `• <b>${esc(s.name)}</b> <i>(${esc(marks)})</i>\n  ${esc(s.description.slice(0, 160))}`;
      });
      await io.reply(`<b>Skills</b>\n${lines.join("\n")}${skills.length > 40 ? `\n…and ${skills.length - 40} more.` : ""}`);
      return;
    }
    case "install": {
      const [url, ...names] = args.split(/\s+/).filter(Boolean);
      if (!url) return void (await io.reply("Send a GitHub link: /install https://github.com/anthropics/skills\nA link to one folder installs just that skill; names after the link pick some: /install <i>link</i> pdf docx"));
      const found = (await call("POST", "/packs/preview", { url })) as { name: string; skills: { name: string; description: string }[] };
      if (!names.length && found.skills.length > 12) {
        return void (await io.reply(`<b>${esc(found.name)}</b> has ${found.skills.length} skills. Name the ones you want after the link:\n${found.skills.slice(0, 60).map((s) => `• <code>${esc(s.name)}</code> ${esc(s.description.slice(0, 90))}`).join("\n")}`));
      }
      const r = (await call("POST", "/packs", { url, skills: names.length ? names : undefined })) as { pack: { name: string; skills: { name: string }[] }; skipped: string[] };
      await io.reply(`📦 Installed from <b>${esc(r.pack.name)}</b>: ${esc(r.pack.skills.map((s) => s.name).join(", "))}.${r.skipped.length ? `\nAlready installed: ${esc(r.skipped.join(", "))}.` : ""}\nYour bots see them from their next message.`);
      return;
    }
    case "practice": {
      const link = await need(io);
      if (!link) return;
      const r = (await call("POST", `/chats/${encodeURIComponent(link.chat_id)}/practice`)) as { runId?: string; skipped?: string; evidence?: { runs: number; replies: number; signals: number; problems: number } };
      if (!r.runId) return void (await io.reply(`Not started: ${esc(r.skipped ?? "nothing to learn from yet")}.`));
      const e = r.evidence;
      await io.reply(`🏋️ Practice session started${e ? `: looking back over ${e.runs} run${e.runs === 1 ? "" : "s"}, ${e.replies} repl${e.replies === 1 ? "y" : "ies"}${e.signals ? ` (${e.signals} you corrected or rated down)` : ""}${e.problems ? ` and ${e.problems} reported problem${e.problems === 1 ? "" : "s"}` : ""}` : ""}. Its report will arrive here.`);
      return;
    }
    case "yolo": {
      const link = await need(io);
      if (!link) return;
      const chat = await chatOf(ctx, link);
      const want = args.trim().toLowerCase();
      if (want === "on" || want === "off") {
        await call("POST", `/chats/${encodeURIComponent(chat.id)}/yolo`, { on: want === "on" });
        return void (await io.reply(
          want === "on"
            ? "🚀 <b>YOLO mode is on</b> for this chat. The bots run commands, change files and use connected services without asking you first, and they won't stop to ask questions. Your block and ask-first rules, tools you turned off, bots with no machine access, the spend caps and /stopall still apply.\nTurn it off with /yolo off."
            : "YOLO mode is off. Risky actions wait for your approval again.",
        ));
      }
      return void (await io.reply(`YOLO mode is <b>${chat.yolo ? "on" : "off"}</b> for this chat.\n${chat.yolo ? "Nothing here waits for your approval. /yolo off turns it off." : "With it on, the bots act without asking you first and don't stop for questions. /yolo on turns it on."}`));
    }
    case "todo": {
      const link = await need(io);
      if (!link) return;
      const base = `/chats/${encodeURIComponent(link.chat_id)}/todos`;
      const [verb, ...rest] = args.trim().split(/\s+/);
      if (verb === "add" && rest.length) {
        const t = (await call("POST", base, { title: rest.join(" ") })) as { n: number };
        return void (await io.reply(`📋 Added #${t.n}. The bots see it at the start of every turn.`));
      }
      if ((verb === "done" || verb === "drop") && /^#?\d+$/.test(rest[0] ?? "")) {
        const t = (await call("PATCH", `${base}/${rest[0].replace("#", "")}`, { status: verb === "done" ? "done" : "dropped", note: rest.slice(1).join(" ") || (verb === "done" ? "closed by you" : "dropped by you") })) as { n: number; title: string };
        return void (await io.reply(`${verb === "done" ? "✔️ Done" : "✖️ Dropped"}: #${t.n} ${esc(t.title)}`));
      }
      const open = (await call("GET", base)) as { n: number; title: string; status: string; note: string | null; runStatus?: string }[];
      if (!open.length) return void (await io.reply("Nothing is open. When a bot starts background work or promises a follow-up, it is listed here until the result has reached you.\nAdd one: /todo add <i>text</i>"));
      await io.reply(`📋 <b>Open work</b>\n${open.map((t) => `#${t.n} ${esc(t.title)} <i>(${t.status === "waiting" ? "waiting on you" : t.runStatus ? `run ${t.runStatus}` : "open"}${t.note ? `; ${esc(t.note)}` : ""})</i>`).join("\n")}\n\n/todo done <i>3</i> · /todo drop <i>3</i> · /todo add <i>text</i>`);
      return;
    }
    case "tasks": {
      const link = await need(io);
      if (!link) return;
      const base = `/chats/${encodeURIComponent(link.chat_id)}/tasks`;
      const [verb, ...rest] = args.trim().split(/\s+/);
      const num = (rest[0] ?? "").replace("#", "");
      if (verb === "add" && rest.length) {
        const r = (await call("POST", base, { title: rest.join(" ") })) as { created: boolean; task: { n: number; title: string } };
        return void (await io.reply(r.created ? `🗂 Added task #${r.task.n}: ${esc(r.task.title)}` : `🗂 Already covered by #${r.task.n}: ${esc(r.task.title)}`));
      }
      if (verb === "start" && /^\d+$/.test(num)) {
        const r = (await call("POST", `${base}/${num}/start`)) as { why?: string; task: { n: number; title: string; stage: string } };
        return void (await io.reply(r.why ? `#${r.task.n}: ${esc(r.why)}` : `☁️ A worker is on #${r.task.n} ${esc(r.task.title)}`));
      }
      if ((verb === "done" || verb === "cancel" || verb === "reopen") && /^\d+$/.test(num)) {
        const t = (await call("PATCH", `${base}/${num}`, { stage: verb === "done" ? "done" : verb === "cancel" ? "canceled" : "queued" })) as { n: number; title: string; stage: string };
        return void (await io.reply(`🗂 #${t.n} ${esc(t.title)}: ${t.stage.replace("_", " ")}`));
      }
      const all = (await call("GET", `${base}?closed=5`)) as { n: number; title: string; stage: string; statusLine: string | null; wake: string | null; question: { question: string } | null }[];
      if (!all.length) return void (await io.reply("The task board is empty. Ask the team for something and the Lead turns it into tasks, or /tasks add <i>outcome</i>."));
      const icon: Record<string, string> = { queued: "⏳", in_progress: "☁️", for_review: "❓", done: "✔️", canceled: "✖️" };
      await io.reply(
        `🗂 <b>Task board</b>\n${all.map((t) => `${icon[t.stage] ?? "•"} #${t.n} <b>${esc(t.title)}</b>${t.statusLine ? `\n   <i>${esc(t.statusLine)}</i>` : ""}${t.stage === "queued" && t.wake ? `\n   wakes when: ${esc(t.wake)}` : ""}${t.stage === "for_review" && t.question ? `\n   asks: ${esc(t.question.question)}` : ""}`).join("\n")}\n\n/tasks start <i>3</i> · /tasks done <i>3</i> · /tasks cancel <i>3</i> · /tasks reopen <i>3</i> · /tasks add <i>outcome</i>`,
      );
      return;
    }
    case "problems": {
      const open = (await call("GET", "/problems?status=open")) as { id: string; bot: string | null; what: string; details: string | null; created_at: string }[];
      if (!open.length) return void (await io.reply("No open problems. When a bot can't do something because of its setup (a failing tool, a missing key), it reports it here."));
      for (const p of open.slice(0, 8)) {
        await io.reply(`⚠️ <b>${esc(p.what)}</b>\n<i>${esc(p.bot ?? "A bot")}, ${esc(p.created_at.slice(0, 16).replace("T", " "))}</i>${p.details ? `\n<pre>${esc(p.details.slice(0, 1200))}</pre>` : ""}`, {
          buttons: [[{ text: "✔️ Done", data: await cb(ctx, { a: "problem", id: p.id }) }]],
          silent: true,
        });
      }
      return;
    }
    case "memory": {
      const link = io.link;
      const chat = link ? await chatOf(ctx, link) : null;
      if (chat) {
        // the team's memory as it is laid out: what it shares, what each bot keeps, what is known about the user
        const view = (await call("GET", `/chats/${encodeURIComponent(chat.id)}/memory`)) as { scopes: { scope: string; botId?: string; title: string; files: { path: string; bytes: number }[] }[] };
        const names = new Map((await allBots(ctx)).map((b) => [b.id, b.name]));
        const label = (sc: { scope: string; botId?: string }) => (sc.scope === "shared" ? "shared" : sc.scope === "user" ? "user" : (names.get(sc.botId ?? "") ?? "bot"));
        const asked = /^(.+?)\/(.+)$/.exec(args.trim());
        if (asked) {
          const sc = view.scopes.find((x) => label(x).toLowerCase() === asked[1].trim().toLowerCase());
          if (!sc) return void (await io.reply(`No memory called "${esc(asked[1])}" here. Send /memory to see what there is.`));
          const q = new URLSearchParams({ scope: sc.scope, path: `/${asked[2].trim().replace(/^\/+/, "")}` });
          if (sc.botId) q.set("bot", sc.botId);
          const f = (await call("GET", `/chats/${encodeURIComponent(chat.id)}/memory/file?${q}`).catch(() => null)) as { path: string; content: string } | null;
          if (!f) return void (await io.reply("No such file. Send /memory to see what there is."));
          return void (await io.reply(`<b>${esc(label(sc))}${esc(f.path)}</b>\n<pre>${esc(f.content.trim().slice(0, 3500))}</pre>`));
        }
        if (!args.trim()) {
          const icon = (x: string) => (x === "shared" ? "👥" : x === "user" ? "👤" : "🧠");
          const groups = view.scopes.map((sc) => `${icon(sc.scope)} <b>${esc(sc.title)}</b>\n${sc.files.length ? sc.files.map((f) => `• <code>${esc(label(sc))}${esc(f.path)}</code>`).join("\n") : "• nothing yet"}`);
          const first = view.scopes.find((x) => x.files.length);
          await io.reply(`${groups.join("\n\n")}${first ? `\n\nRead one: <code>/memory ${esc(label(first))}${esc(first.files[0].path)}</code>` : ""}`);
          return;
        }
      }
      const bot = args ? await findBot(ctx, args) : chat ? (await getBot(ctx.db, chat.leadId ?? chat.botIds[0]))?.bot : null;
      const q = new URLSearchParams();
      if (bot) q.set("bot", bot.id);
      if (chat) q.set("chat", chat.id);
      const d = await call("GET", `/brain/digest?${q}`);
      const mems = d.memories as { store: string; path: string; content: string }[];
      if (!mems.length) return void (await io.reply("No memories yet."));
      await io.reply(mems.slice(0, 20).map((m) => `<b>${esc(m.store)}${esc(m.path)}</b>\n${esc(m.content.trim().slice(0, 300))}`).join("\n\n"));
      return;
    }
    case "wrapup": {
      const link = await need(io);
      if (!link) return;
      const entries = (await loadThread(ctx, link.chat_id, 120)).filter((e) => e.kind !== "note");
      const names = new Map((await allBots(ctx)).map((b) => [b.id, b.name]));
      const transcript = entries
        .map((e) => (e.kind === "user" ? `[User]: ${e.text}` : e.kind === "bot" ? `[${names.get(e.botId ?? "") ?? "Bot"}]: ${e.turn ? displayText(e.turn) : e.text}` : e.kind === "handoff" ? `[${names.get(e.botId ?? "") ?? "Bot"} -> ${names.get(e.toBotId ?? "") ?? "Bot"}]: ${e.text}` : `[Goal]: ${e.text}`))
        .join("\n\n");
      if (!transcript.trim()) return void (await io.reply("Nothing to review yet."));
      const chat = await chatOf(ctx, link);
      await call("POST", "/retro", { chatId: link.chat_id, transcript: transcript.slice(-60_000), signals: `${chat.goal ? `Goal: ${chat.goal}. ` : ""}The user ended the task from Telegram.` });
      await io.reply("🧑‍🏫 The Coach is reviewing this chat. New lessons show up in /learning.");
      return;
    }
    case "teach": {
      const link = await need(io);
      if (!link) return;
      const target = io.msg.reply_to_message ? await ctx.db.prepare("SELECT * FROM tg_messages WHERE tg_chat_id = ? AND message_id = ?").bind(io.tgChat, io.msg.reply_to_message.message_id).first<{ entry_id: string | null; bot_id: string | null }>() : null;
      if (!target?.entry_id || !target.bot_id || !args) return void (await io.reply("Reply to a bot's message with /teach <i>how it should have answered</i>. The Coach learns your preference from the difference."));
      const entry = await getEntry(ctx, link.chat_id, target.entry_id);
      const before = entry ? (entry.turn ? displayText(entry.turn) : entry.text) : "";
      if (!before) throw new Error("I can't find that reply any more");
      await call("POST", "/feedback/edit", { chatId: link.chat_id, botId: target.bot_id, before, after: args });
      await io.reply("🧑‍🏫 Thanks. The Coach will learn how you like it.", { replyTo: io.msg.message_id });
      return;
    }
    case "retry":
    case "edit": {
      const link = await need(io);
      if (!link) return;
      if (name === "edit" && !args.trim()) return void (await io.reply("/edit <i>new text</i> replaces your last message and asks again."));
      const thread = await loadThread(ctx, link.chat_id, 200);
      const last = thread.findLast((e) => e.kind === "user");
      const at = last ? await entrySeq(ctx, link.chat_id, last.id) : null;
      if (!at) return void (await io.reply("There's no message of yours to answer again."));
      if (name === "retry") await laneMessage(ctx, link, at.entry, undefined, { fromSeq: at.seq + 1, appendUser: false });
      else {
        const user: LaneEntry = { id: `tg-edit-${randomBytes(6).toString("hex")}`, kind: "user", text: args.slice(0, 100_000), attachments: at.entry.attachments, at: new Date().toISOString() };
        await laneMessage(ctx, link, user, undefined, { fromSeq: at.seq, appendUser: true });
      }
      return;
    }
    case "clear": {
      const link = await need(io);
      if (!link) return;
      await io.reply("Start this chat's conversation fresh? Bots forget the conversation; memories, skills and files stay.", { buttons: [[{ text: "🧹 Clear", data: await cb(ctx, { a: "clear", chat: link.chat_id }) }]] });
      return;
    }

    // ---- library ----
    case "pages": {
      const link = await need(io);
      if (!link) return;
      const pages = await listPages(ctx, link.chat_id);
      if (!pages.length) return void (await io.reply("No pages yet. Bots save plans, specs and reports here."));
      await io.reply(`📚 <b>Library</b>\n${pages.map((p) => `• ${esc(p.title)}`).join("\n")}\n\n/page <i>title</i> opens one.`);
      return;
    }
    case "page": {
      const link = await need(io);
      if (!link) return;
      const p = await getPage(ctx, link.chat_id, args);
      if (!p) return void (await io.reply("No page with that title. /pages lists them."));
      if (p.markdown.length > 3500) await tgUpload(ctx.env, io.tgChat, `${p.title.replace(/[^\w.-]+/g, "_")}.md`, p.markdown, `📄 ${p.title}`, "text/markdown");
      else await io.reply(`📄 <b>${esc(p.title)}</b>\n${mdToHtml(p.markdown)}`);
      return;
    }

    // ---- machine ----
    case "sh": {
      const link = await need(io);
      if (!link) return;
      if (!args) return void (await io.reply("Usage: /sh <i>command</i> (runs in /workspace on the team machine; risky commands ask first)."));
      const chat = await chatOf(ctx, link);
      const r = await io.api("POST", `/chats/${chat.id}/machine/exec`, { command: args, timeoutS: 300, botId: chat.leadId ?? chat.botIds[0] });
      if (!r.ok || !r.body) throw new Error(((await r.json().catch(() => ({}))) as { error?: string }).error ?? "the machine failed");
      const text = await r.text();
      let out = "";
      let end = "";
      for (const chunk of text.split("\n\n")) {
        if (!chunk.startsWith("data:")) continue;
        const e = JSON.parse(chunk.slice(5)) as Record<string, any>;
        if (e.type === "output") out += e.data;
        else if (e.type === "exit") end = e.timedOut ? "timed out" : `exit ${e.code}`;
        else if (e.type === "denied") end = `not run: ${e.reason}`;
        else if (e.type === "error") end = `error: ${e.message}`;
      }
      const shown = out.length > 3300 ? "…" + out.slice(-3300) : out;
      await io.reply(`<code>$ ${esc(args.slice(0, 200))}</code> → ${esc(end || "done")}${shown.trim() ? `\n<pre>${esc(shown)}</pre>` : ""}`);
      return;
    }
    case "files":
    case "ls": {
      const link = await need(io);
      if (!link) return;
      const chat = await chatOf(ctx, link);
      const r = await call("POST", `/chats/${chat.id}/machine/files/list`, { path: args || "/workspace", botId: chat.leadId ?? chat.botIds[0] });
      const entries = r.entries as { name: string; type: string; size: number }[];
      await io.reply(`📂 <code>${esc(args || "/workspace")}</code>\n${entries.slice(0, 60).map((e) => `${e.type === "dir" ? "📁" : "📄"} ${esc(e.name)}${e.type === "file" ? ` <i>${e.size} B</i>` : ""}`).join("\n") || "(empty)"}`);
      return;
    }
    case "cat": {
      const link = await need(io);
      if (!link) return;
      if (!args) return void (await io.reply("Usage: /cat <i>path</i>"));
      const chat = await chatOf(ctx, link);
      const r = await call("POST", `/chats/${chat.id}/machine/files/read`, { path: args, botId: chat.leadId ?? chat.botIds[0], limit: 2000 });
      const content = String(r.content ?? "");
      if (content.length > 3500) await tgUpload(ctx.env, io.tgChat, args.split("/").pop() || "file.txt", content, args);
      else await io.reply(`<code>${esc(args)}</code>\n<pre>${esc(content)}</pre>`);
      return;
    }
    case "preview": {
      const link = await need(io);
      if (!link) return;
      const port = Number(args);
      if (!Number.isInteger(port) || port < 1 || port > 65535) return void (await io.reply("Usage: /preview <i>port</i> (a server a bot started, e.g. 3000)"));
      const r = await call("POST", `/chats/${link.chat_id}/machine/preview`, { port });
      await io.reply(`🌐 Preview of port ${port} (works for 12 hours):`, { buttons: [[{ text: "Open", url: r.url }]] });
      return;
    }
    case "restart": {
      const link = await need(io);
      if (!link) return;
      await io.reply("Restart the team machine? Running processes stop; files in /workspace and memories stay.", { buttons: [[{ text: "🔄 Restart", data: await cb(ctx, { a: "reset", chat: link.chat_id }) }]] });
      return;
    }

    // ---- safety ----
    case "spend": {
      const s = await call("GET", "/spend");
      await io.reply(`💰 This hour ${dollars(s.hourUsd)} / ${dollars(s.limits.hourlyUsd)}\nToday ${dollars(s.dayUsd)} / ${dollars(s.limits.dailyUsd)}${s.subscriptionDayUsd ? `\nOn your Claude subscription today: ${dollars(s.subscriptionDayUsd)} (not counted)` : ""}\nAt most ${s.limits.maxConcurrentRuns} runs at once${s.blocked ? `\n⚠️ ${esc(s.blocked)}` : ""}`);
      return;
    }
    case "limits": {
      if (!args) return void (await runCommand(io, "spend", ""));
      const body: Record<string, number> = {};
      for (const [k, field] of [["daily", "dailyUsd"], ["hourly", "hourlyUsd"], ["concurrent", "maxConcurrentRuns"]] as const) {
        const m = new RegExp(`${k}\\s+\\$?(\\d+(?:\\.\\d+)?)`, "i").exec(args);
        if (m) body[field] = Number(m[1]);
      }
      if (!Object.keys(body).length) throw new Error("e.g. /limits daily 20 hourly 5 concurrent 2");
      await call("PUT", "/settings/limits", body);
      await runCommand(io, "spend", "");
      return;
    }
    case "stopall": {
      await io.reply("Stop everything? Every run and loop stops, the queue empties, and schedules, heartbeats and triggers pause until /resume.", { buttons: [[{ text: "🛑 Stop everything", data: await cb(ctx, { a: "stopall" }) }]] });
      return;
    }
    case "resume": {
      await call("POST", "/control/resume");
      await io.reply("🟢 Resumed. Schedules, heartbeats and triggers run again.");
      return;
    }
    case "audit": {
      const r = await io.api("GET", "/audit?format=csv");
      await tgUpload(ctx.env, io.tgChat, `forge-audit-${new Date().toISOString().slice(0, 10)}.csv`, await r.text(), "Audit log", "text/csv");
      return;
    }
    case "provider": {
      const p = await call("GET", "/settings/provider");
      await io.reply(`<b>Model provider</b>: ${esc(p.kind)} at <code>${esc(p.baseUrl)}</code>\nKey: ${p.hasKey ? "set" : "⚠️ not set"} · Claude subscription: ${p.subscription ? "on" : "off"}\nFast <code>${esc(p.models.fast)}</code> · Build <code>${esc(p.models.build)}</code> · Deep <code>${esc(p.models.deep)}</code>\n\nKeys stay on your server (/etc/forge/forge.env), never in Telegram.`);
      return;
    }
    default:
      await io.reply("I don't know that command. /help lists them.");
  }
}

async function changeTeam(io: Incoming, link: Link, op: string, bot: BotRecord): Promise<void> {
  const chat = await chatOf(io.ctx, link);
  const next: ChatRecord = { ...chat, botIds: [...chat.botIds] };
  if (op === "addbot") {
    if (next.botIds.includes(bot.id)) return void (await io.reply(`${esc(bot.name)} is already here.`));
    if (link.kind === "private") return void (await io.reply("The private chat is one bot. Make a group and run /team for a team."));
    if (next.botIds.length >= MAX_TEAM) throw new Error(`a team has at most ${MAX_TEAM} bots`);
    next.botIds.push(bot.id);
  } else if (op === "removebot") {
    if (!next.botIds.includes(bot.id)) return void (await io.reply(`${esc(bot.name)} isn't on this team.`));
    if (next.botIds.length === 1) throw new Error("a team needs at least one bot");
    next.botIds = next.botIds.filter((id) => id !== bot.id);
    if (next.leadId === bot.id) next.leadId = next.botIds[0];
  } else {
    if (!next.botIds.includes(bot.id)) throw new Error(`${bot.name} isn't on this team (/addbot first)`);
    next.leadId = bot.id;
  }
  await caller(io)("PUT", `/chats/${chat.id}`, next);
  await io.reply(op === "addbot" ? `➕ ${botLine(bot)} joined.` : op === "removebot" ? `➖ ${esc(bot.name)} left the team.` : `⭐ ${esc(bot.name)} is now the Lead.`);
}

/** Buttons that belong to commands (telegram.ts handles approvals, ratings, outcomes and learning). */
export async function onCommandButton(
  ctx: Ctx,
  a: Record<string, any>,
  h: { tgChat?: string; msgId?: number; ack: (t?: string) => Promise<unknown>; call: (m: string, p: string, b?: unknown) => Promise<Record<string, any>> },
): Promise<boolean> {
  const done = async (text: string) => {
    await h.ack(text);
    if (h.tgChat && h.msgId) await tg(ctx.env, "editMessageReplyMarkup", { chat_id: h.tgChat, message_id: h.msgId, reply_markup: { inline_keyboard: [] } }).catch(() => undefined);
  };
  const io = h.tgChat ? await incomingFor(ctx, h.tgChat) : null;
  switch (a.a) {
    case "wiz": {
      if (!io) return false;
      const raw = await kvGet(ctx, `tg:wiz:${h.tgChat}`);
      if (!raw) { await h.ack("That setup was finished or cancelled."); return true; }
      await done("✓");
      await wizardAdvance(io, JSON.parse(raw) as Wizard, String(a.v));
      return true;
    }
    case "use": {
      if (!io) return false;
      await done("✓");
      await useBot(io, a.bot);
      return true;
    }
    case "addbot": {
      if (!io?.link) return false;
      const bot = (await getBot(ctx.db, a.bot))?.bot;
      if (!bot) return false;
      await done("✓");
      await changeTeam(io, io.link, "addbot", bot);
      return true;
    }
    case "stoprun":
      await h.call("POST", `/runs/${a.run}/stop`);
      await done("Stopping");
      return true;
    case "hb": {
      const hb = await h.call("PUT", `/chats/${a.chat}/heartbeat`, { every: a.every, timezone: await userTimeZone(ctx) });
      await done(hb.every === "off" ? "Heartbeat off" : `Heartbeat every ${hb.every}`);
      return true;
    }
    case "routine":
      if (a.op === "run") await h.call("POST", `/routines/${a.id}/run`);
      else if (a.op === "delete") await h.call("DELETE", `/routines/${a.id}`);
      else await h.call("PATCH", `/routines/${a.id}`, { paused: a.op === "pause" });
      await done(a.op === "run" ? "Started" : a.op === "delete" ? "Deleted" : a.op === "pause" ? "Paused" : "Resumed");
      return true;
    case "trigger":
      if (a.op === "test") await h.call("POST", `/triggers/${a.id}/test`, { test: true, from: "Telegram" });
      else if (a.op === "delete") await h.call("DELETE", `/triggers/${a.id}`);
      else await h.call("PATCH", `/triggers/${a.id}`, { enabled: a.op === "resume" });
      await done(a.op === "test" ? "Test event sent" : a.op === "delete" ? "Deleted" : a.op === "pause" ? "Paused" : "Resumed");
      return true;
    case "goal":
      if (a.op === "review") await h.call("POST", `/goals/${a.id}/review`);
      else await h.call("PATCH", `/goals/${a.id}`, { status: a.op });
      await done(a.op === "review" ? "Review started" : a.op === "archived" ? "Archived" : a.op === "paused" ? "Paused" : "Resumed");
      return true;
    case "clear":
      await exclusive(ctx, a.chat, () => clearThread(ctx, a.chat));
      publish(ctx, a.chat, { type: "cleared" });
      await done("Cleared");
      if (h.tgChat) await send(ctx, h.tgChat, "🧹 Fresh start. Memories, skills and files are still here.");
      return true;
    case "reset":
      await h.call("POST", `/chats/${a.chat}/machine/reset`);
      await done("Restarted");
      return true;
    case "stopall": {
      const r = await h.call("POST", "/control/stop-all");
      await done("Stopped");
      if (h.tgChat) await send(ctx, h.tgChat, `🛑 Stopped everything${r.runs != null ? ` (${r.runs} runs)` : ""}. /resume to start again.`);
      return true;
    }
  }
  return false;
}

/** Rebuild enough of an Incoming for a button press in that chat. */
async function incomingFor(ctx: Ctx, tgChat: string): Promise<Incoming> {
  const { linkOf, apiFor } = await import("./telegram.ts");
  const link = await linkOf(ctx, tgChat);
  const isGroup = !tgChat.match(/^\d+$/) || Number(tgChat) < 0;
  return {
    ctx,
    msg: { message_id: 0, chat: { id: Number(tgChat), type: isGroup ? "group" : "private" } },
    tgChat,
    isGroup,
    link,
    reply: (html, o) => send(ctx, tgChat, html, o),
    api: apiFor(ctx),
  };
}

export type { LaneEntry };
