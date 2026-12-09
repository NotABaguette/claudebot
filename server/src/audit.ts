import type { Db } from "./db.ts";
import { nowIso } from "./http.ts";

/** One line of the audit log: who did what. Callers never pass secret values. */
export interface AuditEntry {
  actor: string;
  action: string;
  target?: string;
  detail?: unknown;
  runId?: string;
}

export interface AuditRow {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string | null;
  detail: string | null;
  run_id: string | null;
}

export async function audit(db: Db, e: AuditEntry): Promise<void> {
  const detail = e.detail === undefined ? null : typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail);
  await db
    .prepare("INSERT INTO audit (at, actor, action, target, detail, run_id) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(nowIso(), e.actor.slice(0, 200), e.action.slice(0, 100), e.target?.slice(0, 2000) ?? null, detail?.slice(0, 4000) ?? null, e.runId ?? null)
    .run()
    .catch((err) => console.warn("audit write failed", err));
}

export async function auditRows(db: Db, opts: { since?: string; limit?: number } = {}): Promise<AuditRow[]> {
  const limit = Math.max(1, Math.min(Number(opts.limit) || 1000, 50_000));
  return (await db.prepare("SELECT * FROM audit WHERE at >= ? ORDER BY id LIMIT ?").bind(opts.since ?? "", limit).all<AuditRow>()).results;
}

const cell = (v: unknown) => {
  const s = v === null || v === undefined ? "" : String(v);
  return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
};

export function auditCsv(rows: AuditRow[]): string {
  const cols: (keyof AuditRow)[] = ["id", "at", "actor", "action", "target", "detail", "run_id"];
  return [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\n") + "\n";
}
