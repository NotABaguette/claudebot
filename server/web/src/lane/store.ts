import { useEffect, useSyncExternalStore } from "react";
import { get, newId, post } from "../api.ts";
import type { BotTag, Entry, HubEvent, LaneEvent } from "../types.ts";

/**
 * One store per open chat: the thread from the server plus what is happening right now, folded from the
 * chat's event stream (GET /chats/:id/events). Everything is keyed by entry id, so an event seen twice
 * (replay after a reconnect) changes nothing.
 */

export interface LiveStep {
  label: string;
  /** The tool's name, for its icon. */
  tool?: string;
  command?: boolean;
  output?: string;
  exit?: number | null;
  running?: boolean;
}
export interface LiveApproval {
  id: string;
  command: string;
  reason: string;
  state: "pending" | "allowed" | "denied" | "error";
  error?: string;
}

export interface Item {
  key: string;
  entry: Entry;
  bot?: BotTag;
  /** Still streaming. */
  live?: boolean;
  /** This bot has the floor but may say nothing: it is shown once it says or does something. */
  quiet?: boolean;
  status?: string;
  steps?: LiveStep[];
  approvals?: LiveApproval[];
  /** Optimistic user message not confirmed yet, or one that failed to send. */
  pending?: boolean;
  failed?: string;
  /** Something that happened outside the conversation (background runs, notices). */
  system?: { tone: "info" | "error" | "cloud"; title?: string; runId?: string; approval?: LiveApproval };
  stopped?: boolean;
}

export interface ChatState {
  items: Item[];
  loaded: boolean;
  hasMore: boolean;
  running?: string;
  queued: number;
  connection: "connecting" | "live" | "reconnecting";
  error?: string;
}

const MAX_OUTPUT = 64_000;

const TOOL_LABEL: Record<string, string> = {
  compact_history: "Summarized its earlier work to stay within the model's window",
  save_page: "Saved a page to the library",
  remember: "Remembered something",
  load_skill: "Loaded a skill",
  propose_skill: "Proposed a new skill",
  read_file: "Read a file",
  write_file: "Wrote a file",
  edit_file: "Edited a file",
  start_background_task: "Started a background run",
  handoff: "Handed off",
  web_search: "Searched the web",
  read_page: "Read a web page",
  crawl_site: "Read pages of a site",
  find_tools: "Looked for a connected tool",
  call_tool: "Used a connected tool",
  memory: "Used the team's memory",
  background_tasks: "Checked on background work",
  todo: "Updated the list of open work",
  ask_user: "Asked you a question",
};
export const toolLabel = (name: string) => TOOL_LABEL[name] ?? name;

class ChatStore {
  chatId: string;
  state: ChatState = { items: [], loaded: false, hasMore: false, queued: 0, connection: "connecting" };
  private listeners = new Set<() => void>();
  private es?: EventSource;
  private lastId?: string;
  private refs = 0;
  private retry?: number;

  constructor(chatId: string) {
    this.chatId = chatId;
  }

  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };
  getSnapshot = () => this.state;

  private set(patch: Partial<ChatState> | ((s: ChatState) => Partial<ChatState>)) {
    const p = typeof patch === "function" ? patch(this.state) : patch;
    this.state = { ...this.state, ...p };
    for (const fn of this.listeners) fn();
  }

  private upsert(items: Item[], item: Item): Item[] {
    const i = items.findIndex((x) => x.key === item.key);
    if (i < 0) return [...items, item];
    const next = items.slice();
    next[i] = { ...items[i], ...item };
    return next;
  }

  private update(key: string, fn: (it: Item) => Item) {
    this.set((s) => {
      const i = s.items.findIndex((x) => x.key === key);
      if (i < 0) return {};
      const items = s.items.slice();
      items[i] = fn(items[i]);
      return { items };
    });
  }

  // ---------- connection ----------

  retain() {
    this.refs++;
    if (this.refs === 1) {
      this.connect();
      document.addEventListener("visibilitychange", this.onVisible);
      window.addEventListener("online", this.onVisible);
    }
  }

  release() {
    this.refs--;
    if (this.refs > 0) return;
    this.es?.close();
    this.es = undefined;
    clearTimeout(this.retry);
    document.removeEventListener("visibilitychange", this.onVisible);
    window.removeEventListener("online", this.onVisible);
  }

  private onVisible = () => {
    if (document.visibilityState !== "visible") return;
    if (!this.es || this.es.readyState === EventSource.CLOSED) this.connect();
  };

  private connect() {
    this.es?.close();
    const url = `/chats/${encodeURIComponent(this.chatId)}/events${this.lastId ? `?after=${encodeURIComponent(this.lastId)}` : ""}`;
    const es = new EventSource(url, { withCredentials: true });
    this.es = es;
    this.set({ connection: this.state.loaded ? "reconnecting" : "connecting" });
    es.onmessage = (m) => {
      if (m.lastEventId) this.lastId = m.lastEventId;
      try {
        this.apply(JSON.parse(m.data) as HubEvent);
      } catch (e) {
        console.warn("bad event", e);
      }
    };
    es.addEventListener("resync", () => this.resync());
    es.onerror = () => {
      this.set({ connection: "reconnecting" });
      if (es.readyState === EventSource.CLOSED) {
        clearTimeout(this.retry);
        this.retry = window.setTimeout(() => this.refs > 0 && this.connect(), 3000);
      }
    };
  }

  private async resync() {
    this.set((s) => ({ items: s.items.filter((i) => i.pending || i.failed) }));
    await this.loadThread();
  }

  async loadThread() {
    try {
      const r = await get<{ entries: Entry[]; hasMore: boolean; status: { running?: string; queued: string[] } }>(`/chats/${encodeURIComponent(this.chatId)}/thread?limit=60`);
      this.set((s) => {
        const ids = new Set(r.entries.map((e) => e.id));
        const keep = s.items.filter((i) => !ids.has(i.key) && (i.live || i.pending || i.failed || i.system));
        return { items: [...r.entries.map((e) => ({ key: e.id, entry: e })), ...keep], loaded: true, hasMore: r.hasMore, running: r.status.running, queued: r.status.queued.length, error: undefined };
      });
    } catch (e) {
      this.set({ error: (e as Error).message, loaded: true });
    }
  }

  async loadOlder() {
    const first = this.state.items.find((i) => i.entry.seq !== undefined);
    if (!first?.entry.seq) return;
    const r = await get<{ entries: Entry[]; hasMore: boolean }>(`/chats/${encodeURIComponent(this.chatId)}/thread?limit=60&before=${first.entry.seq}`);
    this.set((s) => {
      const have = new Set(s.items.map((i) => i.key));
      return { items: [...r.entries.filter((e) => !have.has(e.id)).map((e) => ({ key: e.id, entry: e })), ...s.items], hasMore: r.hasMore };
    });
  }

  // ---------- events ----------

  apply(ev: HubEvent) {
    switch (ev.type) {
      case "hello":
        this.set({ connection: "live", running: ev.status?.running, queued: ev.status?.queued.length ?? 0 });
        if (!this.state.loaded) void this.loadThread();
        return;
      case "resync":
        void this.resync();
        return;
      case "queued":
        this.set((s) => ({ items: this.upsert(s.items, { key: ev.user.id, entry: ev.user, pending: false, failed: undefined }), queued: s.queued + 1 }));
        return;
      case "started":
        // a turn a bot was given because its background work ended was never in the queue
        this.set((s) => ({ running: ev.turnId, queued: ev.wake ? s.queued : Math.max(0, s.queued - 1) }));
        return;
      case "added":
        // a background run ended: its note joins the thread
        this.set((s) => ({ items: this.upsert(s.items, { key: ev.entry.id, entry: ev.entry }) }));
        return;
      case "lane":
        this.applyLane(ev.event);
        return;
      case "done":
        this.set((s) => {
          let items = s.items
            // a bot that had the floor and never said or did anything leaves no trace
            .filter((i) => !(i.live && i.quiet && !i.entry.text && !i.steps?.length && !i.approvals?.length))
            .map((i) => (i.live ? { ...i, live: false, status: undefined, stopped: ev.aborted || undefined, steps: i.steps?.map((st) => ({ ...st, running: false })) } : i));
          for (const e of ev.added) {
            if (e.silent) {
              items = items.filter((x) => x.key !== e.id);
              continue;
            }
            const i = items.findIndex((x) => x.key === e.id);
            if (i >= 0) items[i] = { ...items[i], entry: e };
            else items = [...items, { key: e.id, entry: e }];
          }
          if (ev.error) items = [...items, { key: `err-${ev.turnId}`, entry: { id: `err-${ev.turnId}`, kind: "note", text: ev.error, at: new Date().toISOString(), canRate: false }, system: { tone: "error" } }];
          return { items, running: s.running === ev.turnId ? undefined : s.running };
        });
        return;
      case "feed":
        this.applyFeed(ev.kind, ev.data);
        return;
      case "cleared":
        this.set({ items: [] });
        return;
      case "rewound":
        // a retry or an edit took the end of the thread out: show the thread as the server has it now
        void this.resync();
        return;
      case "deleted":
        this.set({ items: [], error: "This chat was deleted." });
        return;
    }
  }

  private applyLane(e: LaneEvent) {
    switch (e.type) {
      case "turn_started":
        this.set((s) => ({ items: this.upsert(s.items, { key: e.entry.id, entry: e.entry, bot: e.bot, live: true, status: "thinking", steps: [], quiet: e.quiet }) }));
        return;
      case "text":
        this.update(e.entryId, (it) => ({ ...it, status: undefined, entry: { ...it.entry, text: it.entry.text + e.text } }));
        return;
      case "command":
        this.update(e.entryId, (it) => ({ ...it, status: "running a command", steps: [...(it.steps ?? []), { label: `$ ${e.command.split("\n")[0]}`, command: true, output: "", running: true }] }));
        return;
      case "command_output":
        this.update(e.entryId, (it) => {
          const steps = (it.steps ?? []).slice();
          const last = steps.at(-1);
          if (last?.command && (last.output ?? "").length < MAX_OUTPUT) steps[steps.length - 1] = { ...last, output: (last.output ?? "") + e.data };
          return { ...it, steps };
        });
        return;
      case "command_done":
        this.update(e.entryId, (it) => {
          const steps = (it.steps ?? []).slice();
          const last = steps.at(-1);
          if (last?.command) steps[steps.length - 1] = { ...last, exit: e.exitCode, running: false };
          return { ...it, steps, status: undefined };
        });
        return;
      case "approval":
        this.update(e.entryId, (it) => ({ ...it, status: "waiting for your approval", approvals: [...(it.approvals ?? []).filter((a) => a.id !== e.id), { id: e.id, command: e.command, reason: e.reason, state: "pending" }] }));
        return;
      case "tool":
        if (e.name === "bash") return;
        this.update(e.entryId, (it) => ({ ...it, steps: [...(it.steps ?? []), { label: toolLabel(e.name), tool: e.name }] }));
        return;
      case "turn_finished":
        if (e.entry.silent) {
          // the bot was woken and had nothing to add: its placeholder goes away
          this.set((s) => ({ items: s.items.filter((i) => i.key !== e.entry.id) }));
          return;
        }
        this.update(e.entry.id, (it) => ({ ...it, entry: { ...e.entry, steps: e.entry.steps }, bot: e.bot, live: false, status: undefined, steps: it.steps?.map((s) => ({ ...s, running: false })) }));
        return;
      case "added": {
        const { runId, report } = e.entry;
        const same = (text: string) => text.trim().slice(0, 300) === report?.trim().slice(0, 300);
        // a run's report is in its end note; the copy that streamed in while the run was working would say it twice
        this.set((s) => ({ items: this.upsert(runId && report ? s.items.filter((i) => !(i.system?.tone === "cloud" && i.system.runId === runId && same(i.entry.text))) : s.items, { key: e.entry.id, entry: e.entry }) }));
        return;
      }
    }
  }

  private applyFeed(kind: string, d: any) {
    const at = new Date().toISOString();
    const key = `feed-${kind}-${d?.id ?? ""}-${d?.runId ?? ""}-${at}`;
    const note = (text: string, system: Item["system"], botName?: string) =>
      this.set((s) => ({ items: [...s.items, { key, entry: { id: key, kind: "note", text, at, canRate: false, runId: d?.runId }, system, bot: botName ? { id: "", name: botName, emoji: "☁️" } : undefined }] }));
    switch (kind) {
      case "message":
        if (d?.text) note(String(d.text), { tone: "cloud", runId: d.runId }, d.bot);
        return;
      case "status":
        // how a run ended is a note in the thread now (it survives a reload, and the bots read it too)
        return;
      case "box_approval": {
        if (d?.status !== "pending") return;
        const already = this.state.items.some((i) => i.approvals?.some((a) => a.id === d.id));
        if (already) return;
        note(`${d.bot ?? "A bot"} wants to ${d.tool === "bash" ? "run" : "change"} this`, { tone: "info", runId: d.runId, approval: { id: d.id, command: String(d.command ?? ""), reason: String(d.reason ?? ""), state: "pending" } });
        return;
      }
      case "notice":
        if (d?.title || d?.text) note(d.title ? `${d.title}${d.body ? `\n${d.body}` : ""}` : String(d.text), { tone: "info", runId: d.runId });
        return;
      case "loop":
        if (d?.loop && d.loop.phase !== "start") note(d.loop.phase === "plan" ? "Loop plan ready" : d.loop.achieved ? `Goal achieved after loop ${d.loop.n}` : `Loop ${d.loop.n}/${d.loop.maxLoops} reviewed`, { tone: "info", runId: d.runId });
        return;
    }
  }

  // ---------- actions ----------

  async send(text: string, attachments: unknown[] = []) {
    const clientId = newId("m").replace("_", "-");
    const id = `web-${clientId}`;
    const entry: Entry = { id, kind: "user", text, at: new Date().toISOString(), canRate: false, attachments: (attachments as { kind: string; mediaType?: string; name?: string; data: string }[]).map((a) => ({ type: a.kind as "image", mediaType: a.mediaType ?? "", name: a.name ?? "file", bytes: a.data.length })) };
    this.set((s) => ({ items: [...s.items, { key: id, entry, pending: true }] }));
    try {
      await post(`/chats/${encodeURIComponent(this.chatId)}/messages`, { clientId, text, attachments });
    } catch (e) {
      this.update(id, (it) => ({ ...it, pending: false, failed: (e as Error).message }));
      return { failed: true, payload: { text, attachments } };
    }
    return { failed: false };
  }

  /** Answer a message again (no text), or replace one of yours with `text` and ask again. */
  async redo(entryId: string, text?: string) {
    const body = text === undefined ? {} : { clientId: newId("m").replace("_", "-"), text };
    await post(`/chats/${encodeURIComponent(this.chatId)}/entries/${encodeURIComponent(entryId)}/redo`, body);
  }

  dismiss(key: string) {
    this.set((s) => ({ items: s.items.filter((i) => i.key !== key) }));
  }

  async stop() {
    await post(`/chats/${encodeURIComponent(this.chatId)}/stop`, {});
  }

  setApproval(id: string, state: LiveApproval["state"], error?: string) {
    this.set((s) => ({
      items: s.items.map((i) => ({
        ...i,
        approvals: i.approvals?.map((a) => (a.id === id ? { ...a, state, error } : a)),
        system: i.system?.approval?.id === id ? { ...i.system, approval: { ...i.system.approval, state, error } } : i.system,
      })),
    }));
  }
}

const stores = new Map<string, ChatStore>();

export function chatStore(chatId: string): ChatStore {
  let s = stores.get(chatId);
  if (!s) stores.set(chatId, (s = new ChatStore(chatId)));
  return s;
}

export function useChat(chatId: string): [ChatState, ChatStore] {
  const store = chatStore(chatId);
  useEffect(() => {
    store.retain();
    return () => store.release();
  }, [store]);
  return [useSyncExternalStore(store.subscribe, store.getSnapshot), store];
}

export type { ChatStore };
