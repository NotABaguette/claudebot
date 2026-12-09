import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { del, enc, get, post } from "../api.ts";
import { ItemView } from "../chat/parts.tsx";
import { useChat } from "../lane/store.ts";
import { botMap, qc, setOpenChat, useBots } from "../queries.ts";
import type { Chat as ChatT } from "../types.ts";
import { Composer } from "../ui/Composer.tsx";
import { Loading, TopBar, toastError } from "../ui/kit.tsx";

export function ChatScreen({ id }: { id: string }) {
  const chat = useQuery({ queryKey: ["chat", id], queryFn: () => get<ChatT>(`/chats/${enc(id)}`) });
  const bots = useBots();
  const [state, store] = useChat(id);
  const [menu, setMenu] = useState(false);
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

  const running = !!state.running || state.items.some((i) => i.live);
  const members = (chat.data?.botIds ?? []).map((b) => map.get(b)).filter(Boolean);
  const title = chat.data ? (
    <span>
      {chat.data.botIds.length === 1 ? `${members[0]?.emoji ?? "🤖"} ` : "👥 "}
      {chat.data.title}
      {chat.data.botIds.length > 1 && <span className="muted small"> · {members.map((m) => m!.name).join(", ")}</span>}
    </span>
  ) : (
    "…"
  );

  return (
    <div className="chat">
      <TopBar title={title} back="/">
        <div style={{ position: "relative" }}>
          <button className="icon-btn" onClick={() => setMenu(!menu)} aria-label="Chat menu" aria-expanded={menu}>
            ⋯
          </button>
          {menu && (
            <div className="menu" onClick={() => setMenu(false)}>
              <Link href={`/chats/${id}/settings`}>⚙️ Team & bots</Link>
              <Link href={`/chats/${id}/runs`}>☁️ Background runs</Link>
              <Link href={`/chats/${id}/goals`}>🎯 Goals</Link>
              <Link href={`/chats/${id}/automations`}>⏰ Automations</Link>
              <Link href={`/chats/${id}/library`}>📚 Library</Link>
              <Link href={`/chats/${id}/machine`}>🖥 Machine</Link>
              <button
                onClick={async () => {
                  if (!confirm("Clear this conversation? The bots forget it; memory and skills stay.")) return;
                  await post(`/chats/${enc(id)}/clear`).catch(toastError);
                }}
              >
                🧹 Clear conversation
              </button>
              <button
                style={{ color: "var(--bad)" }}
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
                🗑 Delete chat
              </button>
            </div>
          )}
        </div>
      </TopBar>
      <div
        className="thread"
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className="thread-inner">
          {state.connection !== "live" && state.loaded && <div className="conn">reconnecting…</div>}
          {state.hasMore && (
            <button className="btn small" style={{ alignSelf: "center" }} onClick={() => store.loadOlder().catch(toastError)}>
              Load earlier messages
            </button>
          )}
          {!state.loaded && <Loading />}
          {state.error && <div className="note error">{state.error}</div>}
          {state.loaded && !state.items.length && !state.error && (
            <div className="empty">
              {members.length ? (
                <>
                  <div style={{ fontSize: 40 }}>{members.map((m) => m!.emoji ?? "🤖").join(" ")}</div>
                  <p>Say hello. {members.length > 1 ? "The Lead answers first; mention @Name to ask someone, or @everyone." : ""}</p>
                </>
              ) : (
                <p>Add a bot to this chat in Team & bots.</p>
              )}
            </div>
          )}
          {state.items.map((it) => (
            <ItemView key={it.key} chatId={id} item={it} bots={map} />
          ))}
          {state.queued > 0 && <div className="note">{state.queued} message{state.queued > 1 ? "s" : ""} waiting</div>}
        </div>
      </div>
      <Composer
        draftKey={`draft:${id}`}
        running={running}
        disabled={!members.length}
        placeholder={members.length > 1 ? "Message the team (@Name to pick a bot)" : `Message ${members[0]?.name ?? ""}`}
        onSend={(text, files) => {
          stick.current = true;
          void store.send(text, files);
        }}
        onStop={() => store.stop().catch(toastError)}
      />
    </div>
  );
}
