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

export interface ApprovalRequest {
  chatId: string;
  runId?: string;
  botId?: string;
  botName?: string;
  tool: string; // bash | write_file | ...
  command: string;
  reason: string;
}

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
}

export class Approvals {
  private waiting = new Map<string, (allow: boolean) => void>();
  private db: Db;
  private env: Env;
  private bus: EventEmitter;
  private timeoutMs: number;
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
    await this.db.prepare("UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'").bind(status, nowIso(), id).run();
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
