export type Mode = "fast" | "build" | "deep";

export interface ModeConfig {
  model: string;
  effort: "low" | "medium" | "high" | "xhigh" | "max";
}

/**
 * The tier map. These are the defaults: the owner's settings (modelsettings.ts) replace the model and effort of
 * each tier when they are loaded, at server start, at each run start and chat turn, and when they change.
 */
export const MODES: Record<Mode, ModeConfig> = {
  fast: { model: "claude-haiku-5-5", effort: "low" },
  build: { model: "claude-sonnet-5-5", effort: "medium" },
  deep: { model: "claude-opus-5-5", effort: "high" },
};

/** Models the proxy will forward (the tiers' models, kept in step by modelsettings.ts). Anything else is rejected. */
export const ALLOWED_MODELS = new Set(Object.values(MODES).map((m) => m.model));

/** The tier each background helper's calls use (its model follows the tier's settings). */
export const COACH_TIER: Mode = "build";
export const RUBRIC_TIER: Mode = "fast";

/** Models that accept the server-side refusal fallback ("default" form). Haiku 5.5 has none. */
export const FALLBACK_MODELS = new Set(["claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"]);
export const FALLBACK_BETA = "server-side-fallback-2026-07-01";

export function modeOf(value: unknown): Mode {
  return value === "fast" || value === "deep" ? value : "build";
}

/** Loop mode's Master: plans the goal, judges each loop and steers the next (on the Deep tier). */
export const MASTER_TIER: Mode = "deep";
/** USD per million tokens for the Master's calls, so they count toward the loop's dollar cap (Opus 5.5). */
export const MASTER_PRICE = { input: 4, output: 20, cacheRead: 0.2, cacheWrite: 5 };
