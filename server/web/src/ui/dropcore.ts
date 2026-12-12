// What a drop (or a paste, or the file picker) can put into a composer, decided without the DOM so it can be
// tested on its own (server/test/drop.test.ts). The limits are the chat's attachment limits: the server takes
// images (PNG, JPEG, WebP, GIF), PDFs and text files, at most 5 per message.

export const MAX_ATTACHMENTS = 5;
export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
export const MAX_IMAGE_B64 = 7_000_000;
export const MAX_PDF_BYTES = 10_000_000;
export const MAX_TEXT_BYTES = 300_000;

/** Extensions read as text when the browser gives no type (or a generic one). */
const TEXT_EXT = /\.(txt|md|markdown|json|jsonl|csv|tsv|ts|tsx|js|jsx|mjs|cjs|py|go|rs|swift|kt|java|c|h|cc|cpp|hpp|cs|rb|php|yaml|yml|toml|ini|cfg|conf|env\.example|sh|bash|zsh|sql|html|htm|css|scss|xml|svg|log|diff|patch|tex|rst|lua|r|dart|vue|svelte)$/i;

export interface FileLike {
  name: string;
  type: string;
  size: number;
}

export type FileKind = { kind: "image" | "pdf" | "text" } | { kind: "refused"; reason: string };

/** Which attachment a file becomes, or why it can't be one. */
export function classifyFile(f: FileLike): FileKind {
  const type = (f.type || "").toLowerCase();
  if (type.startsWith("image/") && type !== "image/svg+xml") {
    if (!IMAGE_TYPES.includes(type)) return { kind: "refused", reason: `${f.name}: images must be PNG, JPEG, WebP or GIF` };
    return { kind: "image" };
  }
  if (type === "application/pdf" || (!type && /\.pdf$/i.test(f.name))) {
    if (f.size > MAX_PDF_BYTES) return { kind: "refused", reason: `${f.name} is over 10 MB` };
    return { kind: "pdf" };
  }
  // no type (or a generic one): tried as text, and refused when its bytes turn out not to be (see the NUL check where it is read)
  const untyped = !type || type === "application/octet-stream";
  const texty = untyped || type.startsWith("text/") || /^application\/(json|xml|javascript|x-sh|x-yaml|yaml|toml|sql)/.test(type) || type === "image/svg+xml" || TEXT_EXT.test(f.name);
  if (!texty) return { kind: "refused", reason: `${f.name}: that kind of file can't be attached (use images, PDFs or text files)` };
  if (f.size > MAX_TEXT_BYTES) return { kind: "refused", reason: `${f.name} is over 300 KB` };
  return { kind: "text" };
}

/**
 * The text a drop carries: the links of a text/uri-list (one per line, comments left out) when there are any,
 * else the plain text. Dragging a link from a browser gives both; the link is what was meant.
 */
export function droppedText(uriList: string, plain: string): string {
  const links = uriList
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith("#"));
  if (links.length) return links.join("\n");
  return plain;
}

/** `insert` placed into `value` at the selection, with a space or line break so it doesn't run into the words around it. */
export function insertAt(value: string, start: number, end: number, insert: string): { value: string; caret: number } {
  const s = Math.max(0, Math.min(start, value.length));
  const e = Math.max(s, Math.min(end, value.length));
  const before = value.slice(0, s);
  const after = value.slice(e);
  const multi = insert.includes("\n");
  const pre = before && !/\s$/.test(before) ? (multi ? "\n" : " ") : "";
  const post = after && !/^\s/.test(after) ? (multi ? "\n" : " ") : "";
  const text = pre + insert + post;
  return { value: before + text + after, caret: before.length + text.length };
}

/** Whether a drag carries something a composer takes (files, text or a link), from DataTransfer.types. */
export function acceptsDrag(types: readonly string[]): boolean {
  return types.includes("Files") || types.includes("text/plain") || types.includes("text/uri-list");
}

/** A text file's content for a text-only box, or why it can't go in. */
export function textOnlyRefusal(f: FileLike): string | null {
  const k = classifyFile(f);
  if (k.kind === "refused") return k.reason;
  if (k.kind !== "text") return `${f.name}: this box takes text. Drop images and PDFs into a chat.`;
  return null;
}
