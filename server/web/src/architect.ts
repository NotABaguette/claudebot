import { useSyncExternalStore } from "react";
import { api, newId } from "./api.ts";
import type { ArchitectPreset, ArchitectStep, ArchitectTurn, DesignMember, TeamDesign } from "./types.ts";
import { toast } from "./ui/kit.tsx";

/**
 * The conversation with the team architect. It lives outside the screen that shows it: a design can take a
 * minute or two, so the request keeps running while you look at something else, and the design is still there
 * when you come back (or reload). One session for a new team, one for each team being redesigned.
 */

export type DraftMember = DesignMember & { key: string };
export type Draft = Omit<TeamDesign, "members"> & { members: DraftMember[] };

export interface Session {
  need: string;
  goal: string;
  stage: "brief" | "questions" | "design";
  /** A request is out; `since` is when it left. */
  thinking: boolean;
  since?: number;
  /** Every finished exchange so far, sent back whole each time. */
  turns: ArchitectTurn[];
  /** What the architect said last: its questions, or the design as it wrote it. */
  step: ArchitectStep | null;
  /** The design as you've edited it. */
  design: Draft | null;
  answers: Record<string, string>;
  /** The extras that cost money each time they run: all off until ticked. */
  enable: { metric: boolean; heartbeat: boolean; schedules: number[] };
  kickoff: boolean;
  error: string;
}

const fresh = (): Session => ({ need: "", goal: "", stage: "brief", thinking: false, turns: [], step: null, design: null, answers: {}, enable: { metric: false, heartbeat: false, schedules: [] }, kickoff: true, error: "" });

const sessions = new Map<string, Session>();
const listeners = new Map<string, Set<() => void>>();
const flights = new Map<string, AbortController>();
/** Screens showing a session right now, so a design that lands unseen can say so. */
const watching = new Map<string, number>();

const storageKey = (key: string) => `architect:${key}`;

function load(key: string): Session {
  let s = sessions.get(key);
  if (s) return s;
  s = fresh();
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey(key)) ?? "null") as Partial<Session> | null;
    if (saved && typeof saved === "object") s = { ...s, ...saved, thinking: false, error: "" };
  } catch {
    /* a session that can't be read starts over */
  }
  sessions.set(key, s);
  return s;
}

function set(key: string, next: Session) {
  sessions.set(key, next);
  try {
    sessionStorage.setItem(storageKey(key), JSON.stringify({ ...next, thinking: false, since: undefined, error: "" }));
  } catch {
    /* storage full or off: the session still lives in memory */
  }
  for (const fn of listeners.get(key) ?? []) fn();
}

export const patch = (key: string, p: Partial<Session>) => set(key, { ...load(key), ...p });

export function reset(key: string, keep?: { need: string; goal: string }) {
  flights.get(key)?.abort();
  flights.delete(key);
  set(key, { ...fresh(), ...keep });
}

export function cancel(key: string) {
  flights.get(key)?.abort();
  flights.delete(key);
  patch(key, { thinking: false });
}

const toDraft = (d: TeamDesign): Draft => ({ ...d, members: d.members.map((m) => ({ ...m, key: m.existingId ?? newId("draft") })) });

/** Start from a ready-made design: straight to the design, no model call. Asking for changes later goes to the architect. */
export function fromPreset(key: string, p: ArchitectPreset) {
  flights.get(key)?.abort();
  flights.delete(key);
  set(key, { ...fresh(), need: p.need, stage: "design", step: p.step, design: p.step.design ? toDraft(p.step.design) : null });
}

/**
 * One step of the conversation. `said` is what you answered to the architect's last step (answers to its
 * questions, or a change you want to the design); with nothing said it is the opening brief.
 */
export async function ask(key: string, o: { chatId?: string; said?: { answers?: Record<string, string>; message?: string }; designNow?: boolean } = {}) {
  const s = load(key);
  if (s.thinking) return;
  let turns = s.turns;
  if (o.said && s.step) {
    // the architect builds on the design as you've edited it, not as it first wrote it
    const step: ArchitectStep = s.stage === "design" && s.design ? { ...s.step, design: s.design } : s.step;
    turns = [...turns, { step, ...o.said }];
  } else turns = [];
  const ac = new AbortController();
  flights.set(key, ac);
  patch(key, { thinking: true, since: Date.now(), error: "" });
  try {
    const step = await api<ArchitectStep>("POST", "/architect", { need: s.need.trim(), goal: s.goal.trim() || undefined, chatId: o.chatId, turns, designNow: o.designNow }, { signal: ac.signal });
    if (flights.get(key) !== ac) return;
    const now = load(key);
    if (step.kind === "design" && step.design) {
      set(key, { ...now, thinking: false, turns, step, stage: "design", design: toDraft(step.design), answers: {}, enable: { metric: false, heartbeat: false, schedules: [] }, kickoff: !o.chatId });
      if (!watching.get(key)) toast("Your team design is ready");
    } else {
      set(key, { ...now, thinking: false, turns, step, stage: "questions", answers: {} });
      if (!watching.get(key)) toast("The architect has a question for you");
    }
  } catch (e) {
    if (ac.signal.aborted) return;
    patch(key, { thinking: false, error: (e as Error).message });
  } finally {
    if (flights.get(key) === ac) flights.delete(key);
  }
}

export function useSession(key: string): Session {
  return useSyncExternalStore(
    (fn) => {
      let set = listeners.get(key);
      if (!set) listeners.set(key, (set = new Set()));
      set.add(fn);
      watching.set(key, (watching.get(key) ?? 0) + 1);
      return () => {
        set.delete(fn);
        watching.set(key, Math.max(0, (watching.get(key) ?? 1) - 1));
      };
    },
    () => load(key),
  );
}

/** A schedule line in words, where it is one of the common shapes; the line itself otherwise. */
export function cronInWords(cron: string): string {
  const f = cron.trim().split(/\s+/);
  if (f.length !== 5) return cron;
  const [m, h, dom, mon, dow] = f;
  if (mon !== "*") return cron;
  if (/^\d+$/.test(m) && h === "*" && dom === "*" && dow === "*") return "Every hour";
  const every = /^\*\/(\d+)$/.exec(h);
  if (/^\d+$/.test(m) && every && dom === "*" && dow === "*") return `Every ${every[1]} hours`;
  if (!/^\d+$/.test(m) || !/^\d+$/.test(h)) return cron;
  const at = `${h.padStart(2, "0")}:${m.padStart(2, "0")}`;
  const DAYS = ["Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"];
  if (dom === "*" && dow === "*") return `Every day at ${at}`;
  if (dom === "*" && dow === "1-5") return `Weekdays at ${at}`;
  if (dom === "*" && /^[0-7](,[0-7])*$/.test(dow)) return `${dow.split(",").map((d) => DAYS[Number(d)]).join(" and ")} at ${at}`;
  if (/^\d+$/.test(dom) && dow === "*") return `Day ${dom} of each month at ${at}`;
  return cron;
}
