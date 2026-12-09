import type Anthropic from "@anthropic-ai/sdk";
import { EventEmitter } from "node:events";
import type { Approvals } from "./approvals.ts";
import type { Brain } from "./brain.ts";
import type { Db } from "./db.ts";
import type { Env } from "./env.ts";
import type { Runtime } from "./machine.ts";
import type { Meter } from "./meter.ts";
import type { RunTokens } from "./runproxy.ts";

/** Everything a request handler can reach. Built once in main.ts (and by tests). */
export interface Ctx {
  env: Env;
  db: Db;
  client: Anthropic;
  brain: Brain;
  runtime: Runtime;
  approvals: Approvals;
  /** In-process events: `run:<id>` (run items), `approval` (new/decided approvals). */
  bus: EventEmitter;
  runTokens: RunTokens;
  /** Spend ledger and caps (meter.ts). */
  meter: Meter;
  /** Host path of the Claude Code binary the agent runs use. */
  agentBin: string;
  /** Base URL team machines use to reach this server's model proxy (per-run tokens only). */
  internalUrl: string;
  /** Background work that must not block the response. */
  defer: (p: Promise<unknown>) => void;
}

export function newBus(): EventEmitter {
  const bus = new EventEmitter();
  bus.setMaxListeners(1000);
  return bus;
}
