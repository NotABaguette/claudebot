import { createHash, randomBytes } from "node:crypto";
import { addChatToolProvider, type ChatToolProvider } from "./chatlane.ts";
import type { Ctx } from "./context.ts";
import { getBot, getChat } from "./db.ts";
import { upsertBot, upsertChat } from "./agents.ts";
import { nowIso } from "./http.ts";
import { abort, status as laneStatus, submit, subscribe } from "./lanehub.ts";

/**
 * The live sheet panel: the Forge AI plugin inside ONLYOFFICE (office/onlyoffice-plugin/forge-ai) talks to this
 * module over a same-origin WebSocket (/livesheet/ws, main.ts). The caller is a Nextcloud user, checked by
 * forwarding their Nextcloud cookies to Nextcloud's own OCS user endpoint (NEXTCLOUD_INTERNAL_URL); Forge's
 * operator token plays no part and Forge's own cookies are never forwarded.
 *
 * Each user+document gets its own Forge chat (id ls_<hash>) with the "Forge AI" bot. In those chats the bot's
 * tools are the sheet tools below (chatlane.ts ChatToolProvider): each call is relayed to the plugin, which runs
 * it in the open editor with the documented plugin API (callCommand + Api builder), so every co-editor sees the
 * edit live. Before every write the prior values and formulas are read back and kept: "Undo all" restores them in
 * reverse order. The bot's reply streams to the panel from the chat's own event hub (lanehub.ts).
 */

export const LIVESHEET_LIMITS = { readCells: 5000, writeCells: 2000, rows: 500, undoCells: 50_000, resultChars: 60_000, textChars: 8000 };
export const LIVESHEET_TIMEOUTS = { toolMs: 20_000, authCacheMs: 60_000 };

export const LIVESHEET_BOT = "livesheet";
const CHAT_ID = /^ls_[0-9a-f]{24}$/;

// ---------- who is calling: a Nextcloud session ----------

export interface NcUser {
  id: string;
  name: string;
}

const FORGE_COOKIES = new Set(["__Host-forge_session", "__Host-office_session"]);
const authCache = new Map<string, { user: NcUser; until: number }>();

/** The request's cookies minus Forge's own: what is forwarded to Nextcloud. */
export function nextcloudCookies(header: string | null | undefined): string {
  if (!header) return "";
  return header
    .split(";")
    .map((p) => p.trim())
    .filter((p) => {
      const i = p.indexOf("=");
      return i > 0 && !FORGE_COOKIES.has(p.slice(0, i).trim()) && /^[\x21-\x7e]+$/.test(p) && p.length < 8192;
    })
    .join("; ");
}

/** The signed-in Nextcloud user for these cookies, or null. Answers are cached briefly. */
export async function nextcloudUser(ctx: Ctx, cookieHeader: string | null | undefined): Promise<NcUser | null> {
  const base = ctx.env.NEXTCLOUD_INTERNAL_URL?.replace(/\/+$/, "");
  const cookie = nextcloudCookies(cookieHeader);
  if (!base || !cookie) return null;
  const key = createHash("sha256").update(cookie).digest("hex");
  const hit = authCache.get(key);
  if (hit && hit.until > Date.now()) return hit.user;
  let user: NcUser | null = null;
  try {
    const r = await fetch(`${base}/ocs/v2.php/cloud/user?format=json`, {
      headers: { cookie, "OCS-APIRequest": "true", accept: "application/json" },
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    if (r.status === 200) {
      const body = (await r.json()) as { ocs?: { meta?: { statuscode?: number }; data?: { id?: unknown; "display-name"?: unknown; displayname?: unknown } } };
      const id = body.ocs?.data?.id;
      if (body.ocs?.meta?.statuscode === 200 && typeof id === "string" && /^[\w .@'+-]{1,64}$/.test(id)) {
        const dn = body.ocs.data?.["display-name"] ?? body.ocs.data?.displayname;
        user = { id, name: typeof dn === "string" && dn.trim() ? dn.trim().slice(0, 80) : id };
      }
    }
  } catch {
    user = null;
  }
  if (user) {
    if (authCache.size > 1000) authCache.clear();
    authCache.set(key, { user, until: Date.now() + LIVESHEET_TIMEOUTS.authCacheMs });
  }
  return user;
}

/** A WebSocket from another site must not ride the user's cookies (the Origin must be this host). */
export function sameOrigin(origin: string | undefined, host: string | undefined): boolean {
  if (!origin || !host) return false;
  try {
    return new URL(origin).host.toLowerCase() === host.toLowerCase();
  } catch {
    return false;
  }
}

// ---------- ranges ----------

export interface Range {
  sheet?: string;
  r1: number;
  c1: number;
  r2: number;
  c2: number;
  /** Without the sheet, e.g. B2:D9. */
  a1: string;
  rows: number;
  cols: number;
}

const colNum = (s: string) => [...s].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
export const colName = (n: number): string => (n <= 0 ? "" : colName(Math.floor((n - 1) / 26)) + String.fromCharCode(65 + ((n - 1) % 26)));

export class SheetError extends Error {}

/** "Sheet1!A1:C5", "'My sheet'!B2" or "A1": single cells or rectangles only. */
export function parseRange(raw: unknown): Range {
  const s = String(raw ?? "").trim();
  const m = /^(?:(?:'((?:[^']|'')+)'|([^'!:\\/?*[\]]+))!)?\$?([A-Za-z]{1,3})\$?(\d{1,7})(?::\$?([A-Za-z]{1,3})\$?(\d{1,7}))?$/.exec(s);
  if (!m) throw new SheetError(`"${s.slice(0, 60)}" is not a range like Sheet1!A1:C10`);
  const sheet = m[1] !== undefined ? m[1].replace(/''/g, "'") : m[2];
  if (sheet !== undefined && (!sheet.trim() || sheet.length > 31)) throw new SheetError("bad sheet name");
  let c1 = colNum(m[3].toUpperCase());
  let r1 = Number(m[4]);
  let c2 = m[5] ? colNum(m[5].toUpperCase()) : c1;
  let r2 = m[6] ? Number(m[6]) : r1;
  if (c1 > c2) [c1, c2] = [c2, c1];
  if (r1 > r2) [r1, r2] = [r2, r1];
  if (r1 < 1 || c2 > 16384 || r2 > 1048576) throw new SheetError("range is outside the sheet");
  const a1 = r1 === r2 && c1 === c2 ? `${colName(c1)}${r1}` : `${colName(c1)}${r1}:${colName(c2)}${r2}`;
  return { ...(sheet !== undefined ? { sheet } : {}), r1, c1, r2, c2, a1, rows: r2 - r1 + 1, cols: c2 - c1 + 1 };
}

const label = (r: Range) => (r.sheet ? `${/^[A-Za-z_]\w*$/.test(r.sheet) ? r.sheet : `'${r.sheet.replace(/'/g, "''")}'`}!${r.a1}` : r.a1);

function grid(raw: unknown, r: Range, what: string, cell: (v: unknown) => string | number | boolean | null): (string | number | boolean | null)[][] {
  if (!Array.isArray(raw) || raw.length !== r.rows || raw.some((row) => !Array.isArray(row) || row.length !== r.cols)) {
    throw new SheetError(`${what} must be ${r.rows} row(s) of ${r.cols} cell(s), to fill ${r.a1}`);
  }
  return (raw as unknown[][]).map((row) => row.map(cell));
}

function plainValue(v: unknown): string | number | boolean | null {
  if (v === null || typeof v === "boolean" || (typeof v === "number" && Number.isFinite(v))) return v as null | boolean | number;
  if (typeof v !== "string") throw new SheetError("values are strings, numbers, booleans or null");
  if (v.length > LIVESHEET_LIMITS.textChars) throw new SheetError(`a cell holds at most ${LIVESHEET_LIMITS.textChars} characters`);
  if (v.startsWith("=")) throw new SheetError("a value starting with = is a formula: use sheet_set_formula");
  return v;
}

function formula(v: unknown): string {
  if (typeof v !== "string" || !v.startsWith("=") || v.length > LIVESHEET_LIMITS.textChars) throw new SheetError("each formula is a string starting with =");
  return v;
}

// ---------- sessions: one plugin connection per chat ----------

/** What main.ts hands over: a ws WebSocket, or a fake in tests. */
export interface PluginSocket {
  send(data: string): void;
  close(code?: number, reason?: string): void;
  on(event: "message", fn: (data: unknown) => void): unknown;
  on(event: "close", fn: () => void): unknown;
}

type Cell = { f: string } | { v: string | number | boolean | null };
type UndoStep = { op: "restore"; sheet?: string; r1: number; c1: number; cells: Cell[][] } | { op: "delete_rows" | "insert_rows"; sheet?: string; row: number; count: number };

interface Session {
  ctx: Ctx;
  chatId: string;
  user: NcUser;
  socket: PluginSocket;
  pending: Map<string, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: NodeJS.Timeout }>;
  undo: UndoStep[];
  undoCells: number;
  changes: string[];
  off: () => void;
}

const sessions = new Map<string, Session>();

export function chatIdFor(userId: string, docKey: string): string {
  return `ls_${createHash("sha256").update(`${userId}\n${docKey}`).digest("hex").slice(0, 24)}`;
}

const BOT_INSTRUCTIONS = `You work inside the spreadsheet the user has open, live: everyone editing it sees your changes as you make them.
- Look before you change anything: sheet_list, sheet_used_range, then sheet_read the part you need (in blocks of at most ${LIVESHEET_LIMITS.readCells} cells).
- Write with sheet_write (values) and sheet_set_formula (formulas, which keep the sheet live: prefer them to computed numbers). At most ${LIVESHEET_LIMITS.writeCells} cells per call.
- Keep going until the task is done, then say in two or three sentences what you did and which ranges changed. The user can undo all of it in one click.
- Never invent figures. If something in the sheet does not add up, say where.`;

async function ensureChat(ctx: Ctx, user: NcUser, docKey: string, docTitle: string): Promise<string> {
  if (!(await getBot(ctx.db, LIVESHEET_BOT))) {
    await upsertBot(ctx, { id: LIVESHEET_BOT, name: "Forge AI", emoji: "📊", role: "Spreadsheet assistant in the editor", instructions: BOT_INSTRUCTIONS, mode: "build", webSearch: false, machine: "off" });
  }
  const chatId = chatIdFor(user.id, docKey);
  if (!(await getChat(ctx.db, chatId))) await upsertChat(ctx, { id: chatId, title: `${docTitle || "Spreadsheet"} (${user.name})`.slice(0, 120), botIds: [LIVESHEET_BOT] });
  return chatId;
}

function send(s: Session, msg: Record<string, unknown>): void {
  try {
    s.socket.send(JSON.stringify(msg));
  } catch {
    // closed
  }
}

/** Run one operation in the plugin and wait for its answer. */
function relay(s: Session, name: string, args: Record<string, unknown>, o: { quiet?: boolean; signal?: AbortSignal } = {}): Promise<any> {
  const id = randomBytes(8).toString("hex");
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      s.pending.delete(id);
      reject(new SheetError("the editor did not answer in time"));
    }, LIVESHEET_TIMEOUTS.toolMs);
    s.pending.set(id, { resolve, reject, timer });
    o.signal?.addEventListener("abort", () => {
      if (s.pending.delete(id)) clearTimeout(timer), reject(new SheetError("stopped"));
    });
    send(s, { type: "tool", id, name, args, ...(o.quiet ? { quiet: true } : {}) });
  });
}

function where(r: Range): Record<string, unknown> {
  return { sheet: r.sheet ?? null, a1: r.a1, r1: r.r1, c1: r.c1, r2: r.r2, c2: r.c2, label: label(r) };
}

async function keepForUndo(s: Session, r: Range, signal?: AbortSignal): Promise<void> {
  const n = r.rows * r.cols;
  if (s.undoCells + n > LIVESHEET_LIMITS.undoCells) throw new SheetError("this task has changed as much as one Undo all can take back; ask the user to review and start a new task");
  const snap = (await relay(s, "snapshot", where(r), { quiet: true, signal })) as { cells?: Cell[][] };
  if (!Array.isArray(snap?.cells)) throw new SheetError("the editor could not read the cells before changing them");
  s.undo.push({ op: "restore", sheet: r.sheet, r1: r.r1, c1: r.c1, cells: snap.cells });
  s.undoCells += n;
}

function rowsArgs(input: Record<string, unknown>): { sheet?: string; row: number; count: number } {
  const row = Number(input.row);
  const count = Number(input.count ?? 1);
  if (!Number.isInteger(row) || row < 1 || row > 1048576) throw new SheetError("row: the 1-based row number");
  if (!Number.isInteger(count) || count < 1 || count > LIVESHEET_LIMITS.rows) throw new SheetError(`count: 1 to ${LIVESHEET_LIMITS.rows} rows`);
  const sheet = typeof input.sheet === "string" && input.sheet.trim() ? input.sheet.trim().slice(0, 31) : undefined;
  return { ...(sheet ? { sheet } : {}), row, count };
}

async function runSheetTool(s: Session, name: string, input: Record<string, unknown>, signal?: AbortSignal): Promise<unknown> {
  switch (name) {
    case "sheet_list":
      return relay(s, "list", {}, { signal });
    case "sheet_used_range": {
      const sheet = typeof input.sheet === "string" && input.sheet.trim() ? input.sheet.trim() : null;
      return relay(s, "used_range", { sheet }, { signal });
    }
    case "sheet_read": {
      const r = parseRange(input.range);
      if (r.rows * r.cols > LIVESHEET_LIMITS.readCells) throw new SheetError(`at most ${LIVESHEET_LIMITS.readCells} cells per read; ${r.a1} has ${r.rows * r.cols}. Read it in blocks.`);
      const out = (await relay(s, "read", where(r), { signal })) as { values?: unknown[][]; formulas?: [number, number, string][] };
      const formulas: Record<string, string> = {};
      for (const [dr, dc, f] of out?.formulas ?? []) formulas[`${colName(r.c1 + dc)}${r.r1 + dr}`] = f;
      return { range: label(r), values: out?.values ?? [], ...(Object.keys(formulas).length ? { formulas } : {}) };
    }
    case "sheet_write":
    case "sheet_set_formula": {
      const r = parseRange(input.range);
      if (r.rows * r.cols > LIVESHEET_LIMITS.writeCells) throw new SheetError(`at most ${LIVESHEET_LIMITS.writeCells} cells per write; ${r.a1} has ${r.rows * r.cols}`);
      const data = name === "sheet_write" ? grid(input.values, r, "values", plainValue) : grid(input.formulas, r, "formulas", formula);
      await keepForUndo(s, r, signal);
      await relay(s, name === "sheet_write" ? "write" : "formula", { ...where(r), data }, { signal });
      s.changes.push(label(r));
      return { ok: true, changed: label(r) };
    }
    case "sheet_insert_rows": {
      const a = rowsArgs(input);
      await relay(s, "insert_rows", a, { signal });
      s.undo.push({ op: "delete_rows", ...a });
      s.changes.push(`${a.sheet ? `${a.sheet}!` : ""}${a.row}:${a.row + a.count - 1} (inserted)`);
      return { ok: true };
    }
    case "sheet_delete_rows": {
      const a = rowsArgs(input);
      // the rows' content is kept (across the sheet's used columns) so Undo all can put them back
      const used = (await relay(s, "used_range", { sheet: a.sheet ?? null }, { quiet: true, signal })) as { address?: string };
      const lastCol = /:\$?([A-Z]{1,3})\$?\d+$/.exec(String(used?.address ?? ""))?.[1] ?? /^\$?([A-Z]{1,3})/.exec(String(used?.address ?? ""))?.[1] ?? "A";
      const r = parseRange(`${a.sheet ? `'${a.sheet.replace(/'/g, "''")}'!` : ""}A${a.row}:${lastCol}${a.row + a.count - 1}`);
      await keepForUndo(s, r, signal);
      const kept = s.undo.pop()!;
      await relay(s, "delete_rows", a, { signal });
      // undone in reverse: the rows come back first, then their content
      s.undo.push(kept, { op: "insert_rows", ...a });
      s.changes.push(`${a.sheet ? `${a.sheet}!` : ""}${a.row}:${a.row + a.count - 1} (deleted)`);
      return { ok: true };
    }
    case "sheet_highlight": {
      const r = parseRange(input.range);
      if (r.rows * r.cols > LIVESHEET_LIMITS.writeCells) throw new SheetError(`at most ${LIVESHEET_LIMITS.writeCells} cells per highlight`);
      const color = ["yellow", "green", "red", "blue"].includes(String(input.color)) ? String(input.color) : "yellow";
      await relay(s, "highlight", { ...where(r), color }, { signal });
      return { ok: true };
    }
    default:
      throw new SheetError(`unknown tool ${name}`);
  }
}

const tool = (name: string, description: string, properties: Record<string, unknown>, required: string[]) => ({ name, description, input_schema: { type: "object", additionalProperties: false, properties, required } });
const RANGE = { type: "string", description: "A1 range, optionally with the sheet: Sheet1!A1:C10 or 'My sheet'!B2. Without a sheet: the active sheet." };
const SHEET = { type: "string", description: "sheet name; empty for the active sheet" };

export const SHEET_TOOLS = [
  tool("sheet_list", "The workbook's sheet names and which one is active.", {}, []),
  tool("sheet_used_range", "The address of the part of a sheet that holds data.", { sheet: SHEET }, []),
  tool("sheet_read", `Read values (and formulas, keyed by cell) of a range, at most ${LIVESHEET_LIMITS.readCells} cells.`, { range: RANGE }, ["range"]),
  tool("sheet_write", `Write values into a range, row by row: exactly as many rows and columns as the range, at most ${LIVESHEET_LIMITS.writeCells} cells. Strings, numbers, booleans or null (empties the cell). No formulas here.`, { range: RANGE, values: { type: "array", items: { type: "array", items: {} } } }, ["range", "values"]),
  tool("sheet_set_formula", `Put formulas into a range, row by row, each starting with =, at most ${LIVESHEET_LIMITS.writeCells} cells.`, { range: RANGE, formulas: { type: "array", items: { type: "array", items: { type: "string" } } } }, ["range", "formulas"]),
  tool("sheet_insert_rows", `Insert empty rows before a row (1-based), at most ${LIVESHEET_LIMITS.rows}.`, { sheet: SHEET, row: { type: "integer" }, count: { type: "integer" } }, ["row", "count"]),
  tool("sheet_delete_rows", `Delete rows starting at a row (1-based), at most ${LIVESHEET_LIMITS.rows}.`, { sheet: SHEET, row: { type: "integer" }, count: { type: "integer" } }, ["row", "count"]),
  tool("sheet_highlight", "Colour a range's background to point something out to the user.", { range: RANGE, color: { type: "string", enum: ["yellow", "green", "red", "blue"] } }, ["range"]),
];

export const sheetTools: ChatToolProvider = {
  owns: (chatId) => CHAT_ID.test(chatId),
  defs: SHEET_TOOLS,
  async run(chatId, name, input, signal) {
    const s = sessions.get(chatId);
    if (!s) return { text: "The spreadsheet is not open in the editor right now, so nothing was done. Tell the user to open it with the Forge AI panel.", isError: true };
    try {
      const out = await runSheetTool(s, name, input, signal);
      const text = JSON.stringify(out ?? null);
      return { text: text.length > LIVESHEET_LIMITS.resultChars ? `${text.slice(0, LIVESHEET_LIMITS.resultChars)}… [cut: read a smaller range]` : text };
    } catch (e) {
      return { text: e instanceof SheetError ? e.message : `Failed: ${(e as Error).message}`, isError: true };
    }
  },
};
addChatToolProvider(sheetTools);

/** Pair a plugin connection with the user's chat for this document. */
export async function attachLiveSheet(ctx: Ctx, socket: PluginSocket, user: NcUser, doc: { key?: string | null; title?: string | null }): Promise<string> {
  const docKey = String(doc.key ?? "").slice(0, 200) || "default";
  const chatId = await ensureChat(ctx, user, docKey, String(doc.title ?? "").slice(0, 100));
  const before = sessions.get(chatId);
  if (before) {
    send(before, { type: "error", message: "This document's panel was opened somewhere else." });
    closeSession(before);
    before.socket.close(4000, "replaced");
  }
  const s: Session = { ctx, chatId, user, socket, pending: new Map(), undo: [], undoCells: 0, changes: [], off: () => undefined };
  sessions.set(chatId, s);
  const sub = subscribe(ctx, chatId, undefined, (env) => {
    const ev = env.ev;
    if (ev.type === "started") send(s, { type: "busy" });
    else if (ev.type === "lane" && ev.event.type === "text") send(s, { type: "text", text: ev.event.text });
    else if (ev.type === "lane" && ev.event.type === "turn_started") send(s, { type: "reply" });
    else if (ev.type === "done") {
      const reply = [...ev.added].reverse().find((e) => e.kind === "bot")?.text ?? "";
      if (!laneStatus(ctx, chatId).queued.length) send(s, { type: "done", summary: reply.slice(0, 600), changes: [...new Set(s.changes)], undo: s.undo.length, aborted: ev.aborted, ...(ev.error ? { error: ev.error } : {}) });
    }
  });
  s.off = sub.off;
  socket.on("message", (data) => void onMessage(s, data));
  socket.on("close", () => {
    if (sessions.get(chatId) === s) {
      sessions.delete(chatId);
      closeSession(s);
    }
  });
  send(s, { type: "ready", user: user.name, busy: !!laneStatus(ctx, chatId).running });
  return chatId;
}

function closeSession(s: Session): void {
  s.off();
  for (const [id, p] of s.pending) {
    clearTimeout(p.timer);
    p.reject(new SheetError("the editor closed"));
    s.pending.delete(id);
  }
}

async function onMessage(s: Session, data: unknown): Promise<void> {
  let m: Record<string, any>;
  try {
    m = JSON.parse(String(data));
  } catch {
    return;
  }
  if (!m || typeof m !== "object") return;
  switch (m.type) {
    case "result": {
      const p = s.pending.get(String(m.id));
      if (!p) return;
      s.pending.delete(String(m.id));
      clearTimeout(p.timer);
      if (m.ok) p.resolve(m.data);
      else p.reject(new SheetError(`The editor refused: ${String(m.error ?? "unknown error").slice(0, 300)}`));
      return;
    }
    case "ask": {
      const text = String(m.text ?? "").trim().slice(0, 20_000);
      if (!text) return;
      const st = laneStatus(s.ctx, s.chatId);
      // a new task starts a new Undo all
      if (!st.running && !st.queued.length) (s.undo = []), (s.undoCells = 0), (s.changes = []);
      submit(s.ctx, s.chatId, { id: `ls-${randomBytes(6).toString("hex")}`, kind: "user", text, at: nowIso() }, { surface: "api" });
      return;
    }
    case "stop":
      abort(s.ctx, s.chatId, { dropQueued: true });
      return;
    case "undo": {
      if (laneStatus(s.ctx, s.chatId).running) return send(s, { type: "undone", ok: false, error: "Stop the task first." });
      const steps = s.undo.splice(0).reverse();
      s.undoCells = 0;
      try {
        for (const step of steps) await relay(s, step.op === "restore" ? "restore" : step.op, step as unknown as Record<string, unknown>, { quiet: true });
        s.changes = [];
        send(s, { type: "undone", ok: true, steps: steps.length });
      } catch (e) {
        send(s, { type: "undone", ok: false, error: (e as Error).message });
      }
      return;
    }
  }
}

/** Tests: forget sessions and cached sign-ins. */
export function resetLiveSheet(): void {
  for (const s of sessions.values()) closeSession(s);
  sessions.clear();
  authCache.clear();
}
