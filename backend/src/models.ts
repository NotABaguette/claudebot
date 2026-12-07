export type Mode = "fast" | "build" | "deep";

export interface ModeConfig {
  model: string;
  effort: "low" | "medium" | "high";
}

export const MODES: Record<Mode, ModeConfig> = {
  fast: { model: "claude-haiku-5-5", effort: "low" },
  build: { model: "claude-sonnet-5-5", effort: "medium" },
  deep: { model: "claude-opus-5-5", effort: "high" },
};

/** Models the proxy will forward. Anything else is rejected. */
export const ALLOWED_MODELS = new Set(Object.values(MODES).map((m) => m.model));

export const COACH_MODEL = "claude-sonnet-5-5";
export const RUBRIC_MODEL = "claude-haiku-5-5";

/** Models that accept the server-side refusal fallback ("default" form). Haiku 5.5 has none. */
export const FALLBACK_MODELS = new Set(["claude-sonnet-5-5", "claude-opus-5-5"]);
export const FALLBACK_BETA = "server-side-fallback-2026-07-01";

export function modeOf(value: unknown): Mode {
  return value === "fast" || value === "deep" ? value : "build";
}
