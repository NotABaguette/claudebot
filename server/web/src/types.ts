// Shapes the server sends (see server/src/lanehub.ts, db.ts and the route handlers in index.ts).

export type Mode = "fast" | "build" | "deep";
export type MachinePolicy = "askRisky" | "free" | "askAlways" | "off";

export interface Bot {
  id: string;
  name: string;
  emoji?: string;
  role: string;
  instructions?: string;
  mode?: Mode;
  webSearch?: boolean;
  machine?: MachinePolicy;
  learning?: { memory?: "auto" | "ask" | "off"; skills?: "auto" | "ask" | "off" };
  updatedAt?: string;
}

export interface Chat {
  id: string;
  title: string;
  botIds: string[];
  leadId?: string;
  goal?: string;
  repo?: { url: string; branch?: string };
  updatedAt?: string;
  last?: { text: string; at: string; botId: string | null } | null;
  telegram?: boolean;
  busy?: boolean;
}

export interface PublicStep {
  label: string;
  exit?: number | null;
}
export interface PublicAttachment {
  type: "image" | "pdf" | "text";
  mediaType: string;
  name: string;
  bytes: number;
}
export interface Entry {
  seq?: number;
  id: string;
  kind: "user" | "bot" | "handoff" | "goal" | "note";
  botId?: string;
  toBotId?: string;
  text: string;
  runId?: string;
  at: string;
  canRate: boolean;
  steps?: PublicStep[];
  attachments?: PublicAttachment[];
  /** A reply the bot gave when its background work ended, not in answer to a message. */
  wake?: boolean;
  /** A wake the bot had nothing to add to: not shown. */
  silent?: boolean;
}

export interface BotTag {
  id: string;
  name: string;
  emoji: string;
}

export type LaneEvent =
  | { type: "turn_started"; entry: Entry; bot: BotTag }
  | { type: "turn_finished"; entry: Entry; bot: BotTag }
  | { type: "added"; entry: Entry }
  | { type: "text"; entryId: string; text: string }
  | { type: "command"; entryId: string; command: string }
  | { type: "command_output"; entryId: string; data: string }
  | { type: "command_done"; entryId: string; exitCode: number | null }
  | { type: "approval"; entryId: string; id: string; command: string; reason: string }
  | { type: "tool"; entryId: string; name: string };

export type HubEvent =
  | { type: "hello"; epoch: string; status?: { running?: string; queued: string[] } }
  | { type: "resync" }
  | { type: "queued"; turnId: string; user: Entry; origin: string; position: number }
  | { type: "started"; turnId: string; wake?: boolean }
  | { type: "lane"; turnId: string; event: LaneEvent }
  | { type: "done"; turnId: string; added: Entry[]; aborted: boolean; error?: string; wake?: boolean }
  | { type: "added"; entry: Entry }
  | { type: "feed"; kind: string; data: any }
  | { type: "cleared" }
  | { type: "rewound"; fromSeq: number }
  | { type: "deleted" };

export interface Run {
  id: string;
  chat_id: string;
  bot_id: string | null;
  kind: string;
  status: string;
  title: string | null;
  cost_usd: number;
  created_at: string;
  finished_at: string | null;
  outcome: string | null;
  priority?: number;
}

export interface RunItem {
  id: string;
  kind: "message" | "handoff" | "activity" | "approval" | "status" | "loop";
  bot?: string;
  to?: string;
  text?: string;
  status?: string;
  toolUseId?: string;
  at?: string;
  loop?: { phase: string; n: number; maxLoops: number; achieved?: boolean; checklist?: { item: string; done: boolean; evidence: string }[] };
}

export interface Approval {
  id: string;
  chat_id: string;
  run_id: string | null;
  bot_id: string | null;
  tool: string;
  command: string;
  reason: string;
  status: "pending" | "allowed" | "denied" | "expired";
  created_at: string;
}

export interface FeedRow {
  seq: number;
  chatId: string | null;
  kind: string;
  data: any;
  at: string;
}

export interface Routine {
  id: string;
  chat_id: string;
  bot_id: string | null;
  name: string;
  cron: string | null;
  run_at: string | null;
  timezone: string;
  prompt: string;
  paused: number | boolean;
  created_by: string;
  next_run?: string | null;
  last_run_at?: string | null;
  [k: string]: unknown;
}

export interface Trigger {
  id: string;
  chat_id: string;
  name: string;
  kind: "generic" | "github";
  prompt: string;
  enabled: number | boolean;
  url: string;
  events: string[] | null;
  recent: number;
  [k: string]: unknown;
}

export interface Goal {
  id: string;
  chat_id: string;
  title: string;
  outcome: string | null;
  metric: string;
  unit: string | null;
  target: number | null;
  direction: "up" | "down";
  cadence: string | null;
  value: number | null;
  status: "active" | "paused" | "met" | "archived";
  history: { value: number; evidence: string; at: string; run_id?: string | null }[];
  [k: string]: unknown;
}

export interface Learning {
  id: string;
  bot_id: string | null;
  chat_id: string | null;
  source: string;
  kind: "memory" | "skill";
  action: "upsert" | "delete";
  store: string;
  path: string;
  content: string | null;
  prev_content: string | null;
  reason: string | null;
  status: "pending" | "applied" | "undone" | "rejected" | "forgotten";
  created_at: string;
  /** A skill change: the names of its other files (scripts, reference notes, a tool server). */
  files?: string[];
  /** A skill change waiting for a decision: the whole folder, as JSON (path -> content). */
  files_json?: string | null;
  /** A skill change: what the check before publishing found, as JSON ({tools, check}). */
  meta_json?: string | null;
}

export interface SpendView {
  hourUsd: number;
  dayUsd: number;
  subscriptionDayUsd: number;
  limits: { dailyUsd: number; hourlyUsd: number; maxConcurrentRuns: number };
  blocked: string | null | false;
}

export interface Health {
  ok: boolean;
  apiKey: boolean;
  provider: { kind: string; host: string; models: Record<string, string> };
  subscription: boolean;
  halted: boolean;
  spend: SpendView;
  machine: unknown;
}

export interface ProposedMember {
  existingId: string | null;
  name: string;
  emoji: string;
  role: string;
  instructions: string;
  mode: Mode;
  webSearch: boolean;
  machine: MachinePolicy;
  why: string;
  lead: boolean;
}
export interface Proposal {
  title: string;
  goal: string;
  summary: string;
  kickoff: string;
  members: ProposedMember[];
}
