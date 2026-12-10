import { QueryClient, useQuery } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";
import { get } from "./api.ts";
import type { Approval, Bot, Chat } from "./types.ts";

export const qc = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: true } },
});

export const useBots = () => useQuery({ queryKey: ["bots"], queryFn: () => get<Bot[]>("/bots") });
export const useChats = () => useQuery({ queryKey: ["chats"], queryFn: () => get<Chat[]>("/chats") });
export const usePendingApprovals = () => useQuery({ queryKey: ["approvals", "pending"], queryFn: () => get<Approval[]>("/approvals?status=pending") });

export function botMap(bots: Bot[] | undefined): Map<string, Bot> {
  return new Map((bots ?? []).map((b) => [b.id, b]));
}

/**
 * One stream for everything outside the open chat: which chats are busy, new background results and
 * approvals. It only invalidates queries; the screens refetch what they show.
 */
let es: EventSource | undefined;
let lastId: string | undefined;
let refs = 0;
let unread = new Set<string>();
const subs = new Set<() => void>();
let openChat: string | undefined;

export function setOpenChat(id: string | undefined) {
  openChat = id;
  if (id && unread.delete(id)) {
    unread = new Set(unread);
    subs.forEach((f) => f());
  }
}

function connect() {
  es?.close();
  es = new EventSource(`/events${lastId ? `?after=${encodeURIComponent(lastId)}` : ""}`, { withCredentials: true });
  es.onmessage = (m) => {
    if (m.lastEventId) lastId = m.lastEventId;
    let ev: { type: string; chatId?: string | null; kind?: string; wake?: boolean; added?: unknown[] };
    try {
      ev = JSON.parse(m.data);
    } catch {
      return;
    }
    if (ev.type === "hello") return;
    if (ev.type === "resync") {
      void qc.invalidateQueries();
      return;
    }
    if (["queued", "started", "done", "cleared", "deleted"].includes(ev.type)) void qc.invalidateQueries({ queryKey: ["chats"] });
    if (ev.type === "done" && ev.chatId && ev.chatId !== openChat && (!ev.wake || ev.added?.length)) {
      unread = new Set(unread).add(ev.chatId);
      subs.forEach((f) => f());
    }
    if (ev.type === "feed") {
      if (ev.kind === "box_approval") void qc.invalidateQueries({ queryKey: ["approvals"] });
      if (ev.kind === "status" || ev.kind === "loop") void qc.invalidateQueries({ queryKey: ["runs"] });
      if (ev.kind === "learning") void qc.invalidateQueries({ queryKey: ["learning"] });
      if (ev.kind === "todo") void qc.invalidateQueries({ queryKey: ["todos"] });
      if (ev.kind === "goal" || ev.kind === "notice") void qc.invalidateQueries({ queryKey: ["goals"] });
      if (ev.chatId && ev.chatId !== openChat && ev.kind === "message") {
        unread = new Set(unread).add(ev.chatId);
        subs.forEach((f) => f());
      }
    }
  };
  es.onerror = () => {
    if (es?.readyState === EventSource.CLOSED) setTimeout(() => refs > 0 && connect(), 5000);
  };
}
const onVisible = () => {
  if (document.visibilityState === "visible" && (!es || es.readyState === EventSource.CLOSED)) connect();
};

export function useGlobalEvents() {
  useEffect(() => {
    if (++refs === 1) {
      connect();
      document.addEventListener("visibilitychange", onVisible);
    }
    return () => {
      if (--refs === 0) {
        es?.close();
        es = undefined;
        document.removeEventListener("visibilitychange", onVisible);
      }
    };
  }, []);
}

export function useUnread(): Set<string> {
  return useSyncExternalStore(
    (f) => (subs.add(f), () => subs.delete(f)),
    () => unread,
  );
}
