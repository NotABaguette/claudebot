import type { Env } from "./env.ts";
import { isAnthropicHost, providerOf } from "./gateway.ts";
import type { Mode } from "./models.ts";

/**
 * Which tiers' models can see images and PDFs.
 *
 * MODEL_VISION_TIERS is a comma list of tiers (fast, build, deep; "none" for none). When it is set it is
 * followed exactly. When it is not set: every tier on the official Anthropic API, or when the run is on the
 * Claude plan (both are Claude, which reads images and PDFs); no tier on any other host, since a local or
 * compatible model may be text-only and would be handed bytes it cannot read.
 */
export function visionTiers(env: Env, opts: { subscription?: boolean } = {}): Set<Mode> {
  const raw = env.MODEL_VISION_TIERS?.trim();
  if (raw) return new Set(raw.toLowerCase().split(",").map((s) => s.trim()).filter((s): s is Mode => s === "fast" || s === "build" || s === "deep"));
  const p = providerOf(env);
  const claude = opts.subscription || (p.kind === "anthropic" && isAnthropicHost(p.baseUrl));
  return new Set<Mode>(claude ? ["fast", "build", "deep"] : []);
}

const IMAGE = /\.(png|jpe?g|gif|webp|bmp|tiff?|heic|heif)$/i;
const PDF = /\.pdf$/i;
const WORKBOOK = /\.(xlsx|xlsm|xls|xlsb|ods)$/i;

const DESK =
  "If the Desk tools are connected, use get_extraction for what was read from a scanned page, image or PDF, and xlsx_inspect for a workbook's sheets, cells and formulas. Otherwise read it with a script (for example pandas or openpyxl through Bash).";

/**
 * Why the Read tool should not open this file for a bot on this tier, or null to let it through. Workbooks are
 * always refused (Read shows their zip bytes, not their cells); images and PDFs only for tiers that can't see.
 */
export function readSteer(env: Env, tier: Mode, filePath: string, opts: { subscription?: boolean } = {}): string | null {
  const path = String(filePath ?? "");
  if (WORKBOOK.test(path)) return `Read can't show a workbook's cells. ${DESK}`;
  if ((IMAGE.test(path) || PDF.test(path)) && !visionTiers(env, opts).has(tier)) return `Your model reads text only and can't see ${PDF.test(path) ? "PDFs" : "images"}. ${DESK}`;
  return null;
}
