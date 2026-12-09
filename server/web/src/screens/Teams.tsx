import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation } from "wouter";
import { del, enc, get, newId, put } from "../api.ts";
import { botMap, qc, useBots, useChats, useUnread } from "../queries.ts";
import type { Bot, Chat, MachinePolicy, Mode } from "../types.ts";
import { Act, Field, Loading, Page, Seg, ago, toast } from "../ui/kit.tsx";

export function ChatList() {
  const chats = useChats();
  const bots = useBots();
  const unread = useUnread();
  const map = botMap(bots.data);
  return (
    <Page
      title="Chats"
      actions={
        <Link href="/new" className="btn small primary">
          + New
        </Link>
      }
    >
      {chats.isLoading || chats.error ? (
        <Loading error={chats.error} />
      ) : !chats.data?.length ? (
        <div className="empty">
          <p>No chats yet.</p>
          <Link href="/new" className="btn primary">
            Start a chat
          </Link>
        </div>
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
    const first = map.get(c.botIds[0] ?? "");
    const active = loc === `/chats/${c.id}` || loc.startsWith(`/chats/${c.id}/`);
    return (
      <Link key={c.id} href={`/chats/${c.id}`} className={`item${active ? " active" : ""}`} style={active ? { background: "var(--bg3)" } : undefined}>
        <span className="emoji">{c.botIds.length > 1 ? "👥" : first?.emoji ?? "🤖"}</span>
        <span className="grow">
          <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
            <b className="grow" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {c.title}
            </b>
            {c.telegram && <span title="Linked to Telegram">✈️</span>}
            {!compact && <span className="muted small">{ago(c.last?.at ?? c.updatedAt)}</span>}
          </div>
          {!compact && <div className="sub">{c.last ? `${c.last.botId ? `${map.get(c.last.botId)?.name ?? "Bot"}: ` : "You: "}${c.last.text}` : c.botIds.map((b) => map.get(b)?.name).filter(Boolean).join(", ")}</div>}
        </span>
        {c.busy && <span className="spinner" title="Working" />}
        {unread.has(c.id) && <span className="dot" title="New" />}
      </Link>
    );
  };
  return (
    <div className="stack">
      {!!teams.length && (
        <>
          {!compact && <h3>Teams</h3>}
          {compact && <div className="label">Teams</div>}
          <div className={compact ? "" : "list"}>{teams.map(row)}</div>
        </>
      )}
      {!!solo.length && (
        <>
          {!compact && <h3>Solo</h3>}
          {compact && <div className="label">Solo</div>}
          <div className={compact ? "" : "list"}>{solo.map(row)}</div>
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
  const toggle = (b: string) => setBotIds(botIds.includes(b) ? botIds.filter((x) => x !== b) : [...botIds, b]);
  const save = async () => {
    if (!botIds.length) throw new Error("Pick at least one bot");
    const map = botMap(bots);
    const id = chat?.id ?? newId("chat");
    const t = title.trim() || (botIds.length === 1 ? map.get(botIds[0])!.name : "Team");
    const lead = botIds.length > 1 ? (botIds.includes(leadId) ? leadId : botIds[0]) : undefined;
    await put(`/chats/${enc(id)}`, { id, title: t, botIds, leadId: lead, goal: goal.trim() || undefined, repo: repo.trim() ? { url: repo.trim(), branch: branch.trim() || undefined } : undefined });
    await qc.invalidateQueries({ queryKey: ["chats"] });
    await qc.invalidateQueries({ queryKey: ["chat", id] });
    nav(`/chats/${id}`);
  };
  return (
    <Page title={chat ? "Team & bots" : "New chat"} back={chat ? `/chats/${chat.id}` : "/"}>
      <div className="stack">
        <Field label="Name">
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={botIds.length > 1 ? "e.g. Launch team" : "Optional"} />
        </Field>
        <div className="row">
          <h2 className="grow">Bots</h2>
          <Link href="/bots/new" className="btn small">
            + New bot
          </Link>
        </div>
        {!bots.length && <p className="muted">Create a bot first.</p>}
        <div className="list">
          {bots.map((b) => (
            <label key={b.id} className="item" style={{ cursor: "pointer" }}>
              <input type="checkbox" checked={botIds.includes(b.id)} onChange={() => toggle(b.id)} />
              <span className="emoji">{b.emoji ?? "🤖"}</span>
              <span className="grow">
                <b>{b.name}</b>
                <div className="sub">{b.role}</div>
              </span>
              {botIds.length > 1 && botIds.includes(b.id) && (
                <span className="check small" onClick={(e) => e.stopPropagation()}>
                  <input type="radio" name="lead" checked={(leadId || botIds[0]) === b.id} onChange={() => setLeadId(b.id)} /> Lead
                </span>
              )}
              <Link href={`/bots/${b.id}`} className="btn small ghost" onClick={(e) => e.stopPropagation()}>
                Edit
              </Link>
            </label>
          ))}
        </div>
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
        <div className="row end">
          <Act className="btn primary" onClick={save}>
            {chat ? "Save" : "Create chat"}
          </Act>
        </div>
      </div>
    </Page>
  );
}

// ---------- bots ----------

export function BotList() {
  const bots = useBots();
  return (
    <Page
      title="Bots"
      back="/more"
      actions={
        <Link href="/bots/new" className="btn small primary">
          + New
        </Link>
      }
    >
      {bots.isLoading ? (
        <Loading error={bots.error} />
      ) : (
        <div className="list">
          {bots.data?.map((b) => (
            <Link key={b.id} href={`/bots/${b.id}`} className="item">
              <span className="emoji">{b.emoji ?? "🤖"}</span>
              <span className="grow">
                <b>{b.name}</b>
                <div className="sub">{b.role}</div>
              </span>
              <span className="pill">{b.mode ?? "build"}</span>
            </Link>
          ))}
          {!bots.data?.length && <div className="empty">No bots yet.</div>}
        </div>
      )}
    </Page>
  );
}

export function BotEditor({ id }: { id?: string }) {
  const bots = useBots();
  if (bots.isLoading) return <Loading />;
  const bot = id ? bots.data?.find((b) => b.id === id) : undefined;
  if (id && !bot) return <Loading error={new Error("No such bot")} />;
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
    if (!bot) nav("/new");
  };
  return (
    <Page title={bot ? `${bot.emoji ?? "🤖"} ${bot.name}` : "New bot"} back={bot ? "/bots" : "/new"}>
      <div className="stack">
        {!bot && (
          <div className="row">
            {ROLES.map((r) => (
              <button key={r.name} className="btn small" onClick={() => set({ emoji: r.emoji, name: r.name, role: r.role })}>
                {r.emoji} {r.name}
              </button>
            ))}
          </div>
        )}
        <div className="row" style={{ alignItems: "flex-end" }}>
          <Field label="Emoji">
            <input className="input" style={{ width: 64, textAlign: "center" }} value={b.emoji ?? ""} onChange={(e) => set({ emoji: e.target.value.slice(0, 4) })} />
          </Field>
          <div className="grow">
            <Field label="Name">
              <input className="input" value={b.name} onChange={(e) => set({ name: e.target.value })} />
            </Field>
          </div>
        </div>
        <Field label="Role">
          <input className="input" value={b.role} onChange={(e) => set({ role: e.target.value })} placeholder="What this bot does" />
        </Field>
        <Field label="Personality & instructions">
          <textarea className="input" rows={5} value={b.instructions ?? ""} onChange={(e) => set({ instructions: e.target.value })} />
        </Field>
        <Field label="Thinking">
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
          <input type="checkbox" checked={b.webSearch ?? false} onChange={(e) => set({ webSearch: e.target.checked })} /> Web search
        </label>
        <div className="row">
          <Field label="Learns memories">
            <select className="input" value={b.learning?.memory ?? "auto"} onChange={(e) => set({ learning: { ...b.learning, memory: e.target.value as "auto" } })}>
              <option value="auto">Automatically</option>
              <option value="ask">Ask me</option>
              <option value="off">Off</option>
            </select>
          </Field>
          <Field label="Learns skills">
            <select className="input" value={b.learning?.skills ?? "ask"} onChange={(e) => set({ learning: { ...b.learning, skills: e.target.value as "auto" } })}>
              <option value="auto">Automatically</option>
              <option value="ask">Ask me</option>
              <option value="off">Off</option>
            </select>
          </Field>
        </div>
        <div className="row">
          {bot && (
            <Act
              className="btn danger"
              confirm={`Delete ${bot.name}?`}
              onClick={async () => {
                await del(`/bots/${enc(bot.id)}`);
                await qc.invalidateQueries({ queryKey: ["bots"] });
                nav("/bots");
              }}
            >
              Delete
            </Act>
          )}
          <span className="grow" />
          <Act className="btn primary" onClick={save}>
            Save
          </Act>
        </div>
      </div>
    </Page>
  );
}
