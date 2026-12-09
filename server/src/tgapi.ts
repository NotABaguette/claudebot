import type { Env } from "./env.ts";

/**
 * A small Telegram Bot API client plus the formatting Forge needs: Markdown from the bots becomes
 * Telegram HTML, long replies are split under the 4096-character limit (never inside a code block).
 */

export const TG_LIMIT = 4096;
/** Room left for the "🛠 Engineer:" header and closing tags. */
const CHUNK = 3500;

export class TgError extends Error {
  code: number;
  retryAfter?: number;
  constructor(code: number, message: string, retryAfter?: number) {
    super(message);
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

export function apiBase(env: Env): string {
  return (env.TELEGRAM_API_BASE || "https://api.telegram.org").replace(/\/+$/, "");
}

/** One Bot API call. Retries once after a 429 (flood control) if the wait is short. */
export async function tg<T = any>(env: Env, method: string, params: Record<string, unknown> = {}, token = env.TELEGRAM_BOT_TOKEN): Promise<T> {
  if (!token) throw new TgError(401, "no Telegram bot token");
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${apiBase(env)}/bot${token}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(params),
      signal: AbortSignal.timeout(method === "getUpdates" ? 70_000 : 30_000),
    });
    const data = (await res.json().catch(() => ({ ok: false, description: `HTTP ${res.status}` }))) as { ok: boolean; result?: T; description?: string; error_code?: number; parameters?: { retry_after?: number } };
    if (data.ok) return data.result as T;
    const retry = data.parameters?.retry_after;
    if ((data.error_code ?? res.status) === 429 && retry && retry <= 10 && attempt === 0) {
      await new Promise((r) => setTimeout(r, retry * 1000));
      continue;
    }
    throw new TgError(data.error_code ?? res.status, data.description ?? "Telegram error", retry);
  }
}

/** Upload a file (sendDocument). */
export async function tgUpload(env: Env, chatId: string | number, filename: string, content: string | Uint8Array, caption?: string, mime = "text/plain"): Promise<void> {
  const form = new FormData();
  form.set("chat_id", String(chatId));
  if (caption) form.set("caption", caption.slice(0, 1024));
  form.set("document", new Blob([content], { type: mime }), filename);
  const res = await fetch(`${apiBase(env)}/bot${env.TELEGRAM_BOT_TOKEN}/sendDocument`, { method: "POST", body: form, signal: AbortSignal.timeout(60_000) });
  const data = (await res.json().catch(() => ({}))) as { ok?: boolean; description?: string };
  if (!data.ok) throw new TgError(res.status, data.description ?? "upload failed");
}

/** Download a file a user sent (photo, document). */
export async function tgDownload(env: Env, fileId: string, maxBytes = 10_000_000): Promise<{ bytes: Uint8Array; path: string }> {
  const f = await tg<{ file_path?: string; file_size?: number }>(env, "getFile", { file_id: fileId });
  if (!f.file_path) throw new TgError(400, "Telegram didn't return the file");
  if ((f.file_size ?? 0) > maxBytes) throw new TgError(413, "file is too large (10 MB max)");
  const res = await fetch(`${apiBase(env)}/file/bot${env.TELEGRAM_BOT_TOKEN}/${f.file_path}`, { signal: AbortSignal.timeout(60_000) });
  if (!res.ok) throw new TgError(res.status, "download failed");
  return { bytes: new Uint8Array(await res.arrayBuffer()), path: f.file_path };
}

// ---------- formatting ----------

export function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function inline(s: string): string {
  // code spans first, so their contents stay literal
  const parts = s.split(/(`[^`\n]+`)/g);
  return parts
    .map((p) => {
      if (p.length > 1 && p.startsWith("`") && p.endsWith("`")) return `<code>${esc(p.slice(1, -1))}</code>`;
      let t = esc(p);
      t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, label, url) => `<a href="${url.replace(/"/g, "&quot;")}">${label}</a>`);
      t = t.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>").replace(/__([^_\n]+)__/g, "<b>$1</b>");
      t = t.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>").replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>");
      t = t.replace(/~~([^~\n]+)~~/g, "<s>$1</s>");
      return t;
    })
    .join("");
}

/** Markdown (as bots write it) -> Telegram HTML. */
export function mdToHtml(md: string): string {
  const out: string[] = [];
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const fence = /^\s*```\s*([\w+#.-]*)\s*$/.exec(lines[i]);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) body.push(lines[i++]);
      i++; // closing fence (or end)
      const lang = fence[1] ? ` class="language-${esc(fence[1])}"` : "";
      out.push(`<pre><code${lang}>${esc(body.join("\n"))}</code></pre>`);
      continue;
    }
    const line = lines[i++];
    const h = /^\s{0,3}#{1,6}\s+(.*)$/.exec(line);
    if (h) {
      out.push(`<b>${inline(h[1])}</b>`);
      continue;
    }
    if (/^\s*(?:-\s*){3,}$|^\s*(?:\*\s*){3,}$|^\s*(?:_\s*){3,}$/.test(line)) {
      out.push("──────────");
      continue;
    }
    const quote = /^\s*>\s?(.*)$/.exec(line);
    if (quote) {
      out.push(`<blockquote>${inline(quote[1])}</blockquote>`);
      continue;
    }
    const bullet = /^(\s*)[-*+]\s+(.*)$/.exec(line);
    if (bullet) {
      const box = /^\[([ xX])\]\s+(.*)$/.exec(bullet[2]);
      out.push(`${bullet[1]}${box ? (box[1] === " " ? "☐" : "☑") : "•"} ${inline(box ? box[2] : bullet[2])}`);
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      // tables don't exist in Telegram: keep them readable as monospace
      const rows = [line];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      out.push(`<pre>${esc(rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).join("\n"))}</pre>`);
      continue;
    }
    out.push(inline(line));
  }
  return out.join("\n").replace(/<\/blockquote>\n<blockquote>/g, "\n");
}

/** Split Markdown into pieces that each fit one Telegram message once converted. Code blocks are closed and reopened across a split. */
export function splitMarkdown(md: string, limit = CHUNK): string[] {
  if (md.length <= limit) return [md];
  const chunks: string[] = [];
  let cur = "";
  let openFence: string | null = null;
  const flush = () => {
    if (!cur.trim()) return;
    chunks.push(openFence !== null ? `${cur}\n\`\`\`` : cur);
    cur = openFence !== null ? `\`\`\`${openFence}\n` : "";
  };
  for (const raw of md.split("\n")) {
    let line = raw;
    while (line.length > limit) {
      // a single huge line: hard-split it
      if (cur.length) flush();
      cur += line.slice(0, limit);
      line = line.slice(limit);
      flush();
    }
    if (cur.length + line.length + 1 > limit) flush();
    cur += (cur && !cur.endsWith("\n") ? "\n" : "") + line;
    const f = /^\s*```\s*([\w+#.-]*)\s*$/.exec(line);
    if (f) openFence = openFence === null ? f[1] : null;
  }
  if (cur.trim()) chunks.push(cur);
  return chunks;
}

/** Plain text fallback when Telegram can't parse our HTML. */
export function stripHtml(html: string): string {
  return html.replace(/<\/?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|blockquote|tg-spoiler|span)(?:\s[^<>]*)?>/gi, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
}

/** "🛠 <b>Engineer</b>" */
export function header(bot: { emoji?: string; name: string }): string {
  return `${bot.emoji || "🤖"} <b>${esc(bot.name)}</b>`;
}

export interface Button {
  text: string;
  data?: string;
  url?: string;
}

export function keyboard(rows: Button[][]): { inline_keyboard: { text: string; callback_data?: string; url?: string }[][] } {
  return { inline_keyboard: rows.map((r) => r.map((b) => (b.url ? { text: b.text, url: b.url } : { text: b.text, callback_data: b.data })) ) };
}
