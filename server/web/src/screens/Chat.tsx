import { useQuery } from "@tanstack/react-query";
import { BookOpen, Brain, Brush, Cloud, Cpu, ListTodo, MoreHorizontal, Rocket, Settings2, Target, TerminalSquare, Timer, Trash2, Users } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { del, enc, get, post } from "../api.ts";
import { OpenWork } from "../chat/OpenWork.tsx";
import { ItemView, type RedoCtl, isEmptyReply } from "../chat/parts.tsx";
import { useChat } from "../lane/store.ts";
import { botMap, qc, setOpenChat, useBots } from "../queries.ts";
import type { Bot, Chat as ChatT } from "../types.ts";
import { Avatar, AvatarStack } from "../ui/Avatar.tsx";
import { Composer } from "../ui/Composer.tsx";
import { Bar, Empty, Loading, Spinner, toastError } from "../ui/kit.tsx";

const STARTERS_TEAM = ["What's the plan? Break it into steps and assign them.", "Introduce yourselves and tell me what you need from me.", "What should we do first today?"];
const STARTERS_SOLO = ["What can you help me with?", "Here's what I'm working on:", "Ask me three questions to get started."];

export function ChatScreen({ id }: { id: string }) {
  const chat = useQuery({ queryKey: ["chat", id], queryFn: () => get<ChatT>(`/chats/${enc(id)}`) });
  const bots = useBots();
  const [state, store] = useChat(id);
  const [menu, setMenu] = useState(false);
  const [work, setWork] = useState(false);
  const [, nav] = useLocation();
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const map = botMap(bots.data);

  useEffect(() => {
    setOpenChat(id);
    return () => setOpenChat(undefined);
  }, [id]);

  // keep the newest message in view unless the user scrolled up to read
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [state.items]);
  useEffect(() => {
    stick.current = true;
  }, [id]);
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(false);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [menu]);

  const running = !!state.running || state.items.some((i) => i.live);
  const redo = useMemo(() => {
    const busy = running || state.queued > 0;
    const real = (it: (typeof state.items)[number]) => !it.system && !it.pending && !it.failed && !isEmptyReply(it);
    let lastUser = -1;
    let lastBot = -1;
    state.items.forEach((it, i) => {
      if (!real(it)) return;
      if (it.entry.kind === "user") lastUser = i;
      if (it.entry.kind === "bot") lastBot = i;
    });
    // messages after each position, for "this takes N messages out"
    const after: number[] = new Array(state.items.length).fill(0);
    for (let i = state.items.length - 2, n = 0; i >= 0; i--) {
      if (real(state.items[i + 1])) n++;
      after[i] = n;
    }
    return {
      // (a reply a bot gave when its background work ended answers no message, so there is nothing to ask again)
      ctl: (i: number): RedoCtl => ({ busy, latest: i === lastBot && lastBot > lastUser && !state.items[i].entry.wake, lastUserId: lastUser >= 0 ? state.items[lastUser].entry.id : undefined, after: after[i], answerable: i === lastBot && lastBot > lastUser }),
    };
  }, [state.items, state.queued, running]);
  const members = (chat.data?.botIds ?? []).map((b) => map.get(b)).filter(Boolean) as Bot[];
  const team = members.length > 1;
  const lead = team ? members.find((m) => m.id === chat.data?.leadId) ?? members[0] : undefined;
  const send = (text: string) => {
    stick.current = true;
    void store.send(text, []);
  };

  if (chat.error) return <Loading error={chat.error} />;

  const tools = [
    { href: `/chats/${id}/runs`, icon: <Cloud />, label: "Background runs" },
    { href: `/chats/${id}/goals`, icon: <Target />, label: "Goals" },
    { href: `/chats/${id}/automations`, icon: <Timer />, label: "Automations" },
    { href: `/chats/${id}/memory`, icon: <Brain />, label: "Memory" },
    { href: `/chats/${id}/library`, icon: <BookOpen />, label: "Library" },
    { href: `/chats/${id}/machine`, icon: <TerminalSquare />, label: "Machine" },
  ];

  return (
    <div className="chat">
      <Bar
        title={chat.data?.title ?? " "}
        sub={team ? members.map((m) => m.name).join(", ") : members[0]?.role}
        back="/"
        lead={team ? <AvatarStack bots={members} size="sm" max={3} /> : members[0] && <Avatar bot={members[0]} size="sm" />}
      >
        {chat.data?.yolo && (
          <Link href={`/chats/${id}/settings`} className="pill yolo" title="YOLO mode is on: the bots here act without asking you first. Click to change it.">
            <Rocket /> YOLO
          </Link>
        )}
        {tools.map((t) => (
          <Link key={t.href} href={t.href} className="icon wide-only" title={t.label} aria-label={t.label}>
            {t.icon}
          </Link>
        ))}
        <div style={{ position: "relative" }}>
          <button
            className="icon"
            onClick={(e) => {
              e.stopPropagation();
              setMenu(!menu);
            }}
            aria-label="Chat menu"
            aria-expanded={menu}
          >
            <MoreHorizontal />
          </button>
          {menu && (
            <div className="menu" style={{ right: 0 }}>
              <Link href={`/chats/${id}/settings`}>
                <Settings2 /> Team settings
              </Link>
              <Link href={`/chats/${id}/settings#models`}>
                <Cpu /> Models in this chat
              </Link>
              <button onClick={() => setWork(true)}>
                <ListTodo /> Open work
              </button>
              {team && (
                <button
                  onClick={async () => {
                    const on = !chat.data?.yolo;
                    if (on && !confirm("Turn on YOLO mode for this chat?\n\nThe bots will run commands, change files and use connected services without asking you first, and won't stop to ask questions. Your rules, tools you turned off, the spend caps and Stop everything still apply.")) return;
                    await post(`/chats/${enc(id)}/yolo`, { on }).catch(toastError);
                    await qc.invalidateQueries({ queryKey: ["chat", id] });
                  }}
                >
                  <Rocket /> {chat.data?.yolo ? "Turn YOLO mode off" : "Turn YOLO mode on"}
                </button>
              )}
              <div className="narrow-only">
                {tools.map((t) => (
                  <Link key={t.href} href={t.href}>
                    {t.icon} {t.label}
                  </Link>
                ))}
              </div>
              <div className="sep" />
              <button
                onClick={async () => {
                  if (!confirm("Clear this conversation? The bots forget it; their memory and skills stay.")) return;
                  await post(`/chats/${enc(id)}/clear`).catch(toastError);
                }}
              >
                <Brush /> Clear conversation
              </button>
              <button
                className="danger"
                onClick={async () => {
                  if (!confirm(`Delete "${chat.data?.title}"? Its conversation, pages, schedules and triggers are removed.`)) return;
                  try {
                    await del(`/chats/${enc(id)}`);
                    await qc.invalidateQueries({ queryKey: ["chats"] });
                    nav("/");
                  } catch (e) {
                    toastError(e);
                  }
                }}
              >
                <Trash2 /> Delete chat
              </button>
            </div>
          )}
        </div>
      </Bar>
      <OpenWork chatId={id} bots={map} open={work} onToggle={() => setWork(!work)} />
      <div
        className="thread"
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className="thread-in">
          {state.connection !== "live" && state.loaded && (
            <div className="conn">
              <Spinner /> Reconnecting
            </div>
          )}
          {state.hasMore && (
            <button className="btn sm" style={{ alignSelf: "center" }} onClick={() => store.loadOlder().catch(toastError)}>
              Show earlier messages
            </button>
          )}
          {!state.loaded && <Loading />}
          {state.error && <div className="notice error">{state.error}</div>}
          {state.loaded && !state.items.length && !state.error && chat.data && (
            members.length ? (
              <div className="welcome">
                <div className="ava-row">
                  {members.map((m) => (
                    <Avatar key={m.id} bot={m} size="xl" title={m.name} />
                  ))}
                </div>
                <h2>{chat.data.title}</h2>
                <p>{team ? `${lead?.name} leads and answers first. Mention @Name to ask someone directly, or @everyone.` : members[0].role}</p>
                {chat.data.goal && (
                  <span className="pill ember" style={{ height: "auto", padding: "5px 12px", whiteSpace: "normal" }}>
                    <Target /> {chat.data.goal}
                  </span>
                )}
                <div className="chips">
                  {(team ? STARTERS_TEAM : STARTERS_SOLO).map((s) => (
                    <button key={s} className="chip" onClick={() => send(s)}>
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <Empty icon={<Users />} title="No bots in this chat" action={<Link href={`/chats/${id}/settings`} className="btn primary">Add bots</Link>}>
                Add at least one bot to start talking.
              </Empty>
            )
          )}
          {state.items.map((it, i) => (
            <ItemView key={it.key} chatId={id} item={it} bots={map} ctl={redo.ctl(i)} />
          ))}
          {state.queued > 0 && <div className="notice">{state.queued} message{state.queued > 1 ? "s" : ""} waiting their turn</div>}
        </div>
      </div>
      <Composer
        draftKey={`draft:${id}`}
        running={running}
        disabled={!members.length}
        placeholder={team ? "Message the team" : `Message ${members[0]?.name ?? ""}`}
        onSend={(text, files) => {
          stick.current = true;
          void store.send(text, files);
        }}
        onStop={() => store.stop().catch(toastError)}
      />
    </div>
  );
}
