import type { EventEmitter } from "node:events";
import { pushAll } from "./apns.ts";
import { type Db, addFeed, newId } from "./db.ts";
import type { Env } from "./env.ts";
import { bad, notFound, nowIso } from "./http.ts";

/**
 * Risky commands wait here for the user's Allow / Deny.
 * App open: the request streams to it (SSE) and shows inline. App closed: push + "Waiting for you".
 * No answer in 10 minutes counts as Deny, and the bot is told so.
 */

export const APPROVAL_TIMEOUT_MS = 10 * 60 * 1000;
/** How long a chat (outside a run) remembers a denial of the same action. */
export const DENIAL_MEMORY_MS = 24 * 60 * 60 * 1000;

export interface ApprovalRequest {
  chatId: string;
  runId?: string;
  botId?: string;
  botName?: string;
  tool: string; // bash | write_file | ...
  command: string;
  reason: string;
  /** The user chose to be asked about this themselves: no reviewer answers for them. */
  always?: boolean;
}

/** A second opinion before the user is asked (reviewer.ts). Null: no opinion. */
export type Reviewer = (req: ApprovalRequest) => Promise<{ verdict: "allow" | "ask"; reason: string; warned?: boolean } | null>;

export interface ApprovalRow {
  id: string;
  chat_id: string;
  run_id: string | null;
  bot_id: string | null;
  tool: string;
  command: string;
  reason: string;
  status: "pending" | "allowed" | "denied" | "expired";
  created_at: string;
  decided_at: string | null;
  /** user | reviewer */
  decided_by?: string | null;
}

export class Approvals {
  private waiting = new Map<string, (allow: boolean) => void>();
  private db: Db;
  private env: Env;
  private bus: EventEmitter;
  private timeoutMs: number;
  /** Set when Auto review can be turned on (main.ts): asked before the user is. */
  reviewer?: Reviewer;
  constructor(db: Db, env: Env, bus: EventEmitter, timeoutMs = APPROVAL_TIMEOUT_MS) {
    this.db = db;
    this.env = env;
    this.bus = bus;
    this.timeoutMs = timeoutMs;
  }

  /** Anything left pending by a previous process can never be answered now. */
  async expireStale(): Promise<void> {
    await this.db.prepare("UPDATE approvals SET status = 'expired', decided_at = ? WHERE status = 'pending'").bind(nowIso()).run();
  }

  /**
   * Ask the user. `onCreated` fires with the approval id before waiting (to show it inline).
   * Resolves true only on an explicit Allow.
   */
  async request(req: ApprovalRequest, onCreated?: (id: string) => void, signal?: AbortSignal): Promise<boolean> {
    return (await this.requestReviewed(req, onCreated, signal)).allowed;
  }

  /** The same, saying who answered: the reviewer may let a flagged action through before the user is asked at all. */
  async requestReviewed(req: ApprovalRequest, onCreated?: (id: string) => void, signal?: AbortSignal): Promise<{ allowed: boolean; by: "user" | "reviewer" }> {
    // A denial is final: the same action, asked again in the same run (or the same chat within a day), is refused
    // without asking again, and neither the reviewer nor a retry can turn it into a yes.
    if (await this.deniedBefore(req)) {
      await addFeed(this.db, req.chatId, "notice", { title: `Refused again: ${req.botName ?? "a bot"} asked for something you already denied`, body: req.command.replace(/\s+/g, " ").slice(0, 200), runId: req.runId, quiet: true });
      return { allowed: false, by: "user" };
    }
    const opinion = this.reviewer && !req.always ? await this.reviewer(req).catch(() => null) : null;
    if (opinion?.verdict === "allow") {
      // on the record like any approval, so the history shows what ran without a tap, and why
      const id = newId("apr");
      const at = nowIso();
      const reason = `${req.reason}. Reviewer: ${opinion.reason}`.slice(0, 600);
      await this.db
        .prepare("INSERT INTO approvals (id, chat_id, run_id, bot_id, tool, command, reason, status, created_at, decided_at, decided_by) VALUES (?, ?, ?, ?, ?, ?, ?, 'allowed', ?, ?, 'reviewer')")
        .bind(id, req.chatId, req.runId ?? null, req.botId ?? null, req.tool, req.command.slice(0, 4000), reason, at, at)
        .run();
      await addFeed(this.db, req.chatId, "notice", { title: `The reviewer let ${req.botName ?? "a bot"} go ahead`, body: `${req.command.replace(/\s+/g, " ").slice(0, 200)}\n${opinion.reason}`, runId: req.runId, quiet: true });
      return { allowed: true, by: "reviewer" };
    }
    if (opinion) req = { ...req, reason: `${req.reason}. ${opinion.warned ? "The reviewer advises against it" : "Reviewer"}: ${opinion.reason}`.slice(0, 600) };
    return { allowed: await this.ask(req, onCreated, signal), by: "user" };
  }

  /** Whether the user already denied this exact action (same tool and command) in this run, or this chat today. */
  async deniedBefore(req: Pick<ApprovalRequest, "chatId" | "runId" | "tool" | "command">): Promise<boolean> {
    const since = new Date(Date.now() - DENIAL_MEMORY_MS).toISOString();
    const row = await this.db
      .prepare("SELECT id FROM approvals WHERE status = 'denied' AND chat_id = ? AND tool = ? AND command = ? AND (run_id = ? OR (run_id IS NULL AND ? IS NULL AND decided_at >= ?)) LIMIT 1")
      .bind(req.chatId, req.tool, req.command.slice(0, 4000), req.runId ?? null, req.runId ?? null, since)
      .first<{ id: string }>();
    return !!row;
  }

  private async ask(req: ApprovalRequest, onCreated?: (id: string) => void, signal?: AbortSignal): Promise<boolean> {
    const id = newId("apr");
    const row: ApprovalRow = { id, chat_id: req.chatId, run_id: req.runId ?? null, bot_id: req.botId ?? null, tool: req.tool, command: req.command.slice(0, 4000), reason: req.reason, status: "pending", created_at: nowIso(), decided_at: null };
    await this.db
      .prepare("INSERT INTO approvals (id, chat_id, run_id, bot_id, tool, command, reason, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)")
      .bind(id, row.chat_id, row.run_id, row.bot_id, row.tool, row.command, row.reason, row.created_at)
      .run();
    const decided = new Promise<boolean>((resolve) => {
      const timer = setTimeout(() => this.finish(id, "expired").then(() => resolve(false)), this.timeoutMs);
      const onAbort = () => this.finish(id, "expired").then(() => resolve(false));
      signal?.addEventListener("abort", onAbort, { once: true });
      this.waiting.set(id, (allow) => {
        clearTimeout(timer);
        signal?.removeEventListener("abort", onAbort);
        resolve(allow);
      });
    });
    onCreated?.(id);
    this.bus.emit("approval", { ...row });
    await addFeed(this.db, req.chatId, "box_approval", { id, runId: req.runId, botId: req.botId, bot: req.botName, tool: req.tool, command: row.command, reason: req.reason, status: "pending" });
    await pushAll(this.env, this.db, { title: `${req.botName ?? "A bot"} wants to run a risky command`, body: `${req.reason}: ${row.command.slice(0, 160)}`, chatId: req.chatId, runId: req.runId, approvalId: id }).catch((e) => console.warn("push failed", e));
    return decided;
  }

  async decide(id: string, allow: boolean): Promise<ApprovalRow> {
    const row = await this.get(id);
    if (row.status !== "pending") bad(`approval is ${row.status}`);
    const waiter = this.waiting.get(id);
    if (!waiter) {
      // nobody is waiting any more (server restarted): record it as expired
      await this.finish(id, "expired");
      bad("this request expired");
    }
    await this.finish(id, allow ? "allowed" : "denied");
    waiter(allow);
    return { ...row, status: allow ? "allowed" : "denied" };
  }

  private async finish(id: string, status: ApprovalRow["status"]): Promise<void> {
    if (!this.waiting.has(id)) return;
    this.waiting.delete(id);
    await this.db.prepare("UPDATE approvals SET status = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = 'pending'").bind(status, nowIso(), status === "expired" ? null : "user", id).run();
    const row = await this.get(id);
    this.bus.emit("approval", row);
    await addFeed(this.db, row.chat_id, "box_approval", { id, runId: row.run_id, botId: row.bot_id, tool: row.tool, command: row.command, reason: row.reason, status });
  }

  async get(id: string): Promise<ApprovalRow> {
    const row = await this.db.prepare("SELECT * FROM approvals WHERE id = ?").bind(id).first<ApprovalRow>();
    if (!row) notFound("approval not found");
    return row;
  }

  async list(status?: string): Promise<ApprovalRow[]> {
    const q = status
      ? this.db.prepare("SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT 100").bind(status)
      : this.db.prepare("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 100");
    return (await q.all<ApprovalRow>()).results;
  }
}
