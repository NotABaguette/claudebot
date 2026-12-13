import { useQuery } from "@tanstack/react-query";
import { BellRing, Bot as BotIcon, Rocket, ChevronRight, Crown, Globe, Hammer, LayoutGrid, MessagesSquare, Pencil, Plus, Send, TerminalSquare, Trash2, Users, Wallet, Wand2 } from "lucide-react";
import { useState, type CSSProperties } from "react";
import { Link, useLocation } from "wouter";
import { del, enc, get, newId, put } from "../api.ts";
import { botMap, qc, useBots, useChats, useUnread } from "../queries.ts";
import type { Bot, Chat, MachinePolicy, Mode } from "../types.ts";
import { Avatar, AvatarStack, nameStyle } from "../ui/Avatar.tsx";
import { Act, Empty, Field, Loading, Page, Seg, ago, toast, usd } from "../ui/kit.tsx";
import { ChatTuningSection } from "./ModelSettings.tsx";
import { TeamModelsSection } from "./CustomModels.tsx";

export function ChatList() {
  const chats = useChats();
  const bots = useBots();
  const unread = useUnread();
  const map = botMap(bots.data);
  return (
    <Page
      title="Chats"
      actions={
        <Link href="/new" className="icon" aria-label="New chat with bots you pick" title="New chat">
          <Plus />
        </Link>
      }
    >
      <Link href="/build" className="build-card">
        <span className="ava lg" style={{ "--hue": "var(--ember)" } as CSSProperties}>
          <Hammer style={{ width: 24, height: 24, color: "var(--ember)" }} />
        </span>
        <span className="main-col">
          <b>Build a team</b>
          <span className="muted small">Describe the work; Forge picks the bots.</span>
        </span>
        <ChevronRight />
      </Link>
      {chats.isLoading || chats.error ? (
        <Loading error={chats.error} />
      ) : !chats.data?.length ? (
        <Empty icon={<MessagesSquare />} title="No chats yet">
          Build a team above, or tap + to pick bots yourself.
        </Empty>
      ) : (
        <ChatRows chats={chats.data} map={map} unread={unread} />
      )}
    </Page>
  );
}

export function ChatRows({ chats, map, unread, compact }: { chats: Chat[]; map: Map<string, Bot>; unread: Set<string>; compact?: boolean }) {
  const [loc] = useLocation();
  const teams = chats.filter((c) => c.botIds.length > 1);
  const solo = chats.filter((c) => c.botIds.length <= 1);
  const row = (c: Chat) => {
    const members = c.botIds.map((b) => map.get(b));
    const active = loc === `/chats/${c.id}` || loc.startsWith(`/chats/${c.id}/`);
    const isUnread = unread.has(c.id);
    const snip = c.last ? `${c.last.botId ? `${map.get(c.last.botId)?.name ?? "Bot"}: ` : "You: "}${c.last.text}` : members.map((m) => m?.name).filter(Boolean).join(", ") || "No messages yet";
    return (
      <Link key={c.id} href={`/chats/${c.id}`} className={`chat-row${active ? " active" : ""}${isUnread ? " unread" : ""}`} aria-current={active ? "page" : undefined}>
        {c.botIds.length > 1 ? <AvatarStack bots={members} size={compact ? "sm" : "md"} max={3} /> : <Avatar bot={members[0]} size={compact ? "sm" : "md"} />}
        <span className="meta">
          <span className="top">
            <span className="name">{c.title}</span>
            {c.telegram && <Send className="tg" aria-label="Linked to Telegram" />}
            <span className="when">{ago(c.last?.at ?? c.updatedAt)}</span>
          </span>
          <span className="snip">{snip}</span>
        </span>
        {c.busy ? <span className="live-dot" title="Working" /> : isUnread ? <span className="unread-dot" title="New" /> : null}
      </Link>
    );
  };
  return (
    <div className={compact ? "" : "chat-list"}>
      {!!teams.length && (
        <>
          <div className="rail-label">Teams</div>
          {teams.map(row)}
        </>
      )}
      {!!solo.length && (
        <>
          <div className="rail-label">Solo</div>
          {solo.map(row)}
        </>
      )}
    </div>
  );
}

// ---------- team editor (new chat and its settings) ----------

export function TeamEditor({ id }: { id?: string }) {
  const bots = useBots();
  const existing = useQuery({ queryKey: ["chat", id], queryFn: () => get<Chat>(`/chats/${enc(id!)}`), enabled: !!id });
  if (bots.isLoading || (id && existing.isLoading)) return <Loading />;
  return <TeamForm key={id ?? "new"} chat={existing.data} bots={bots.data ?? []} />;
}

function TeamForm({ chat, bots }: { chat?: Chat; bots: Bot[] }) {
  const [, nav] = useLocation();
  const [title, setTitle] = useState(chat?.title ?? "");
  const [botIds, setBotIds] = useState<string[]>(chat?.botIds ?? []);
  const [leadId, setLeadId] = useState(chat?.leadId ?? "");
  const [goal, setGoal] = useState(chat?.goal ?? "");
  const [repo, setRepo] = useState(chat?.repo?.url ?? "");
  const [branch, setBranch] = useState(chat?.repo?.branch ?? "");
  const [wake, setWake] = useState(chat?.wake !== false);
  const [talk, setTalk] = useState<"all" | "lead">(chat?.talk === "lead" ? "lead" : "all");
  const [yolo, setYolo] = useState(chat?.yolo === true);
  const toggle = (b: string) => setBotIds(botIds.includes(b) ? botIds.filter((x) => x !== b) : [...botIds, b]);
  const lead = botIds.includes(leadId) ? leadId : botIds[0];
  const save = async () => {
    if (!botIds.length) throw new Error("Pick at least one bot");
    if (botIds.length > 5) throw new Error("A team can have at most 5 bots");
    const map = botMap(bots);
    const id = chat?.id ?? newId("chat");
    const t = title.trim() || (botIds.length === 1 ? map.get(botIds[0])!.name : "Team");
    await put(`/chats/${enc(id)}`, { id, title: t, botIds, leadId: botIds.length > 1 ? lead : undefined, goal: goal.trim() || undefined, repo: repo.trim() ? { url: repo.trim(), branch: branch.trim() || undefined } : undefined, wake, talk, yolo });
    await qc.invalidateQueries({ queryKey: ["chats"] });
    await qc.invalidateQueries({ queryKey: ["chat", id] });
    nav(`/chats/${id}`);
  };
  return (
    <Page
      title={chat ? "Team settings" : "New chat"}
      back={chat ? `/chats/${chat.id}` : "/"}
      heading={
        !chat && (
          <div className="page-head">
            <h1>Pick the bots</h1>
            <Link href="/build" className="btn">
              <Hammer /> Let Forge pick
            </Link>
          </div>
        )
      }
    >
      {chat && (
        <div className="card stack layout-summary">
          <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
            <LayoutGrid style={{ width: 20, height: 20, color: "var(--ember)", flex: "none", marginTop: 2 }} />
            <div className="grow" style={{ display: "grid", gap: 4 }}>
              <b>{chat.layout ? chat.layout.shapeName : "This team has no designed layout yet"}</b>
              <span className="muted small">{chat.layout ? chat.layout.why : "The architect can design one from how the team has actually been working: how work is split, where it is checked and what gets written down."}</span>
            </div>
          </div>
          <div className="row">
            <Link href={`/chats/${chat.id}/memory`} className="btn sm">
              Working agreement and memory
            </Link>
            <span className="grow" />
            <Link href={`/build?team=${enc(chat.id)}`} className="btn sm primary">
              <Wand2 /> {chat.layout ? "Redesign this team" : "Design its layout"}
            </Link>
          </div>
        </div>
      )}
      <Field label="Name">
        <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={botIds.length > 1 ? "e.g. Launch team" : "Optional"} />
      </Field>
      <div className="section-title">
        <h2>
          <Users /> Bots <span className="muted small" style={{ fontWeight: 450 }}>{botIds.length ? `${botIds.length} picked` : ""}</span>
        </h2>
        <Link href="/bots/new" className="btn sm">
          <Plus /> New bot
        </Link>
      </div>
      {!bots.length ? (
        <Empty icon={<BotIcon />} title="No bots yet" action={<Link href="/bots/new" className="btn primary">Create a bot</Link>}>
          A chat needs at least one bot. Or let the builder design a team for you.
        </Empty>
      ) : (
        <div className="list">
          {bots.map((b) => {
            const on = botIds.includes(b.id);
            return (
              <label key={b.id} className="item">
                <input type="checkbox" className="switch" checked={on} onChange={() => toggle(b.id)} aria-label={`Include ${b.name}`} />
                <Avatar bot={b} />
                <span className="main-col">
                  <span className="t">{b.name}</span>
                  <span className="s">{b.role}</span>
                </span>
                {botIds.length > 1 && on && (
                  <button type="button" className={`pill${lead === b.id ? " ember" : ""}`} style={{ border: "none", cursor: "pointer" }} onClick={(e) => (e.preventDefault(), setLeadId(b.id))} aria-pressed={lead === b.id}>
                    <Crown /> {lead === b.id ? "Lead" : "Make lead"}
                  </button>
                )}
                <Link href={`/bots/${b.id}`} className="icon sm" aria-label={`Edit ${b.name}`} onClick={(e) => e.stopPropagation()}>
                  <Pencil />
                </Link>
              </label>
            );
          })}
        </div>
      )}
      {botIds.length > 1 && (
        <Field
          label="Who answers when you write to the team"
          hint={
            talk === "all"
              ? "The Lead answers first. Then each teammate has the floor: it speaks if it has something of its own to say, and stays silent if not. They follow the Lead's direction. Every teammate reads each message, so this uses more of your model budget."
              : "Only the Lead answers. A teammate speaks when the Lead hands it work, or when you name it with @Name or write to @everyone. Cheaper and quieter."
          }
        >
          <Seg<"all" | "lead"> value={talk} onChange={setTalk} options={[{ value: "all", label: "Everyone may speak" }, { value: "lead", label: "The Lead first" }]} />
        </Field>
      )}
      {botIds.length > 1 && (
        <Field label="Team goal" hint="Every bot in this chat sees it.">
          <textarea className="input" rows={3} value={goal} onChange={(e) => setGoal(e.target.value)} />
        </Field>
      )}
      <Field label="Repository (optional)" hint="Cloned into the team machine's /workspace.">
        <input className="input" value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/you/project" />
      </Field>
      {repo && (
        <Field label="Branch">
          <input className="input" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="main" />
        </Field>
      )}
      {botIds.length > 1 && (
        <label className={`extra${yolo ? " hot" : ""}`}>
          <input type="checkbox" className="switch" checked={yolo} onChange={(e) => setYolo(e.target.checked)} />
          <Rocket />
          <span className="main-col">
            <b>YOLO mode</b>
            <span className="muted small">
              The bots here act without asking you first: they run commands, change files and use connected services with no approval step, and they don't stop to ask you questions. Use it when you'd rather look at the result than answer prompts.
            </span>
            <span className="muted small">Still in force: your block and ask-first rules, tools you turned off, bots with no machine access, the spend caps and Stop everything. You can turn it off at any moment, and it stops applying at the bots' very next step.</span>
          </span>
        </label>
      )}
      <label className="extra">
        <input type="checkbox" className="switch" checked={wake} onChange={(e) => setWake(e.target.checked)} />
        <BellRing />
        <span className="main-col">
          <b>Wake the bot when its background work ends</b>
          <span className="muted small">The bot that started a background task gets a turn when it finishes, to tell you the result and carry on. Each wake is one more reply from that bot. With this off, the result still lands in the chat and the bot sees it the next time you write.</span>
        </span>
      </label>
      {chat && <TeamBudget chatId={chat.id} />}
      {chat && <ChatTuningSection chatId={chat.id} bots={bots.filter((b) => (chat.botIds ?? []).includes(b.id))} />}
      {chat && <TeamModelsSection chatId={chat.id} />}
      <div className="row end">
        <Act className="btn primary lg" onClick={save} disabled={!botIds.length}>
          {chat ? "Save" : "Start chat"}
        </Act>
      </div>
    </Page>
  );
}

/** The team's own daily compute budget, on top of the caps in Settings → Safety. Saved on its own. */
function TeamBudget({ chatId }: { chatId: string }) {
  const q = useQuery({ queryKey: ["budget", chatId], queryFn: () => get<{ dailyUsd: number | null; dayUsd: number; blocked: string | null }>(`/chats/${enc(chatId)}/budget`) });
  const [value, setValue] = useState<string | null>(null);
  if (!q.data) return null;
  const b = q.data;
  const shown = value ?? (b.dailyUsd == null ? "" : String(b.dailyUsd));
  const pct = b.dailyUsd ? `${Math.min(100, (b.dayUsd / b.dailyUsd) * 100)}%` : "0%";
  const save = async () => {
    const n = shown.trim() === "" ? null : Number(shown);
    if (n !== null && (!Number.isFinite(n) || n < 0)) throw new Error("Enter an amount in dollars, or leave it empty for no limit");
    await put(`/chats/${enc(chatId)}/budget`, { dailyUsd: n });
    setValue(null);
    await qc.invalidateQueries({ queryKey: ["budget", chatId] });
    toast("Saved");
  };
  return (
    <>
      <div className="section-title">
        <h2>
          <Wallet /> Daily budget
        </h2>
      </div>
      <div className="card stack">
        {b.blocked && <div className="notice error" style={{ justifySelf: "start" }}>{b.blocked}</div>}
        <div className="small">
          Last 24 hours {usd(b.dayUsd)}
          {b.dailyUsd != null ? ` of ${usd(b.dailyUsd)}` : ", no limit"}
        </div>
        {b.dailyUsd != null && (
          <div className="meter hot">
            <div style={{ width: pct }} />
          </div>
        )}
        <div className="row" style={{ alignItems: "flex-end" }}>
          <Field label="Daily limit $">
            <input className="input" style={{ width: 90 }} type="number" min={0} value={shown} placeholder="None" onChange={(e) => setValue(e.target.value)} />
          </Field>
          <Act className="btn" onClick={save}>
            Save
          </Act>
        </div>
        <p className="muted small" style={{ margin: 0 }}>
          Model spend by this team in any 24 hours. Once it is reached, the team can't start runs, loops or schedules and its bots' model calls are refused, with the reason shown, until the spend drops. Other teams carry on. The caps in Settings → Safety and Stop everything still apply. Empty or 0: no limit.
        </p>
      </div>
    </>
  );
}

// ---------- bots ----------

export function BotList() {
  const bots = useBots();
  return (
    <Page
      title="Bots"
      back="/more"
      heading={
        <div className="page-head">
          <h1>Bots</h1>
          <Link href="/bots/new" className="btn primary">
            <Plus /> New bot
          </Link>
        </div>
      }
    >
      <p className="lead-text">Each bot keeps its own memory and skills, and can be on any number of teams.</p>
      {bots.isLoading ? (
        <Loading error={bots.error} />
      ) : !bots.data?.length ? (
        <Empty icon={<BotIcon />} title="No bots yet" action={<Link href="/build" className="btn primary"><Hammer /> Build a team</Link>}>
          Create one by hand, or describe the work and let Forge draft the team.
        </Empty>
      ) : (
        <div className="bot-grid">
          {bots.data.map((b) => (
            <Link key={b.id} href={`/bots/${b.id}`} className="bot-card" style={nameStyle(b.id)}>
              <Avatar bot={b} size="lg" />
              <span className="main-col">
                <span className="t who-name">{b.name}</span>
                <span className="s">{b.role}</span>
              </span>
              <span className="tags">
                <span className="pill">{MODE_LABEL[b.mode ?? "build"]}</span>
                {b.webSearch && (
                  <span className="pill">
                    <Globe /> Web
                  </span>
                )}
                {b.machine === "off" ? null : (
                  <span className="pill">
                    <TerminalSquare /> {b.machine === "free" ? "Runs freely" : "Asks first"}
                  </span>
                )}
              </span>
            </Link>
          ))}
        </div>
      )}
    </Page>
  );
}

const MODE_LABEL: Record<Mode, string> = { fast: "Fast", build: "Build", deep: "Deep" };

export function BotEditor({ id }: { id?: string }) {
  const bots = useBots();
  if (bots.isLoading) return <Loading />;
  const bot = id ? bots.data?.find((b) => b.id === id) : undefined;
  if (id && !bot) return <Empty icon={<BotIcon />} title="This bot is gone" action={<Link href="/bots" className="btn">All bots</Link>}>It may have been deleted on another device.</Empty>;
  return <BotForm key={id ?? "new"} bot={bot} />;
}

const ROLES = [
  { emoji: "🛠", name: "Engineer", role: "Software engineer who writes, runs and tests code" },
  { emoji: "🔎", name: "Researcher", role: "Researcher who finds and checks facts with sources" },
  { emoji: "✍️", name: "Writer", role: "Writer who drafts clear, friendly copy" },
  { emoji: "📋", name: "PM", role: "Product manager who plans, breaks down work and keeps the team on track" },
];

function BotForm({ bot }: { bot?: Bot }) {
  const [, nav] = useLocation();
  const [b, setB] = useState<Bot>(bot ?? { id: newId("bot"), name: "", emoji: "🤖", role: "", instructions: "", mode: "build", webSearch: true, machine: "askRisky", learning: { memory: "auto", skills: "ask" } });
  const set = (p: Partial<Bot>) => setB({ ...b, ...p });
  const save = async () => {
    if (!b.name.trim() || !b.role.trim()) throw new Error("A bot needs a name and a role");
    await put(`/bots/${enc(b.id)}`, { ...b, name: b.name.trim(), role: b.role.trim(), updatedAt: undefined });
    await qc.invalidateQueries({ queryKey: ["bots"] });
    toast("Saved");
    if (!bot) nav("/bots");
  };
  return (
    <Page
      title={bot ? bot.name : "New bot"}
      back="/bots"
      heading={
        <div className="bot-hero" style={nameStyle(b.id)}>
          <Avatar bot={b} size="xl" />
          <div style={{ display: "grid", gap: 4 }}>
            <h1 className="who-name">{b.name || "New bot"}</h1>
            <span className="muted">{b.role || "Give it a role below."}</span>
          </div>
        </div>
      }
    >
      {!bot && (
        <div className="examples">
          {ROLES.map((r) => (
            <button key={r.name} type="button" className="chip" onClick={() => set({ emoji: r.emoji, name: r.name, role: r.role })}>
              {r.emoji} {r.name}
            </button>
          ))}
        </div>
      )}
      <div className="card stack">
        <div className="row" style={{ alignItems: "flex-end", flexWrap: "nowrap" }}>
          <Field label="Emoji">
            <input className="input" style={{ width: 64, textAlign: "center", fontSize: 20 }} value={b.emoji ?? ""} onChange={(e) => set({ emoji: e.target.value.slice(0, 8) })} />
          </Field>
          <div className="grow">
            <Field label="Name">
              <input className="input" value={b.name} onChange={(e) => set({ name: e.target.value })} maxLength={40} />
            </Field>
          </div>
        </div>
        <Field label="Role">
          <input className="input" value={b.role} onChange={(e) => set({ role: e.target.value })} placeholder="One line: what this bot does" />
        </Field>
        <Field label="Personality and instructions" hint="How it works, what it owns, and when it should ask you.">
          <textarea className="input" rows={6} value={b.instructions ?? ""} onChange={(e) => set({ instructions: e.target.value })} />
        </Field>
      </div>
      <div className="card stack">
        <h2>How it works</h2>
        <Field label="Thinking" hint="Fast for quick answers, Build for most work, Deep for hard problems.">
          <Seg<Mode> value={b.mode ?? "build"} onChange={(mode) => set({ mode })} options={[{ value: "fast", label: "Fast" }, { value: "build", label: "Build" }, { value: "deep", label: "Deep" }]} />
        </Field>
        <Field label="Team machine">
          <select className="input" value={b.machine ?? "askRisky"} onChange={(e) => set({ machine: e.target.value as MachinePolicy })}>
            <option value="askRisky">Ask before risky commands</option>
            <option value="askAlways">Ask before every command</option>
            <option value="free">Run freely</option>
            <option value="off">No machine access</option>
          </select>
        </Field>
        <label className="check">
          <input type="checkbox" className="switch" checked={b.webSearch ?? false} onChange={(e) => set({ webSearch: e.target.checked })} /> Search the web
        </label>
      </div>
      <div className="card stack">
        <h2>Learning</h2>
        <div className="row" style={{ gap: 14 }}>
          <div className="grow">
            <Field label="New memories">
              <select className="input" value={b.learning?.memory ?? "auto"} onChange={(e) => set({ learning: { ...b.learning, memory: e.target.value as "auto" } })}>
                <option value="auto">Keep automatically</option>
                <option value="ask">Ask me first</option>
                <option value="off">Off</option>
              </select>
            </Field>
          </div>
          <div className="grow">
            <Field label="New skills">
              <select className="input" value={b.learning?.skills ?? "ask"} onChange={(e) => set({ learning: { ...b.learning, skills: e.target.value as "auto" } })}>
                <option value="auto">Keep automatically</option>
                <option value="ask">Ask me first</option>
                <option value="off">Off</option>
              </select>
            </Field>
          </div>
        </div>
      </div>
      <div className="row">
        {bot && (
          <Act
            className="btn danger"
            confirm={`Delete ${bot.name}? Its memory and skills go with it.`}
            onClick={async () => {
              await del(`/bots/${enc(bot.id)}`);
              await qc.invalidateQueries({ queryKey: ["bots"] });
              nav("/bots");
            }}
          >
            <Trash2 /> Delete
          </Act>
        )}
        <span className="grow" />
        <Act className="btn primary lg" onClick={save}>
          {bot ? "Save changes" : "Create bot"}
        </Act>
      </div>
    </Page>
  );
}
