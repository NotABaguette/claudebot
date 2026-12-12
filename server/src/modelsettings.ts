import type { Db } from "./db.ts";
import { kvGet, kvSet } from "./db.ts";
import { HttpError } from "./http.ts";
import { ALLOWED_MODELS, MODES, type Mode } from "./models.ts";

/**
 * The owner's tuning of each model tier (Fast, Build, Deep): which Claude model is behind it, how it thinks,
 * the context window compaction plans around, its reply limit and when it compacts; plus the defaults of a
 * background run (budget, steps). Kept in the server's DB, with defaults equal to what Forge did before.
 *
 * The values are read again at every run start and every chat turn (loadModelSettings), and the tier map in
 * models.ts (MODES, ALLOWED_MODELS) follows them, so every place that names a tier's model uses the new one.
 *
 * Parameters (Claude 5 family, checked against the claude-api reference, models cached 2026-11-03):
 * - effort goes in `output_config.effort`; all four models take low | medium | high | xhigh | max.
 * - thinking: `{type: "adaptive"}` (with `display: "summarized" | "omitted"`) is the only "on" mode. "Off" is
 *   `{type: "disabled"}` on Haiku 5.5 and `{type: "between_tools"}` (no other field) on Sonnet 5.5, both only at
 *   effort high or below; Opus 5.5 and Fable 5.2 can't turn thinking off (400), effort is their only control.
 * - a thinking-token cap (`budget_tokens`) is rejected with a 400 on every one of these models, so there is no
 *   cap to set: effort is how depth is limited. The catalog says so (thinkingCap: false) and the app shows it.
 * - every model has a 1M-token context window by default (no beta header) and 128K max output.
 */

export type Effort = "low" | "medium" | "high" | "xhigh" | "max";
export type ThinkingMode = "adaptive" | "off";
export type ThinkingDisplay = "summarized" | "omitted";

export const EFFORTS: Effort[] = ["low", "medium", "high", "xhigh", "max"];
const OFF_EFFORTS: Effort[] = ["low", "medium", "high"];

export interface ModelSpec {
  id: string;
  label: string;
  maxContext: number;
  maxOutput: number;
  efforts: Effort[];
  /** How thinking is turned off on this model, or null when it can't be. */
  thinkingOff: "disabled" | "between_tools" | null;
  /** Whether a thinking-token cap can be set (budget_tokens): no Claude 5 model takes one. */
  thinkingCap: false;
}

const spec = (id: string, label: string, thinkingOff: ModelSpec["thinkingOff"]): ModelSpec => ({ id, label, maxContext: 1_000_000, maxOutput: 128_000, efforts: EFFORTS, thinkingOff, thinkingCap: false });

/** The models a tier can use. Anything else is refused, here and in the proxy. */
export const MODEL_CATALOG: Record<string, ModelSpec> = {
  "claude-haiku-5-5": spec("claude-haiku-5-5", "Claude Haiku 5.5", "disabled"),
  "claude-sonnet-5-5": spec("claude-sonnet-5-5", "Claude Sonnet 5.5", "between_tools"),
  "claude-opus-5-5": spec("claude-opus-5-5", "Claude Opus 5.5", null),
  "claude-fable-5-2": spec("claude-fable-5-2", "Claude Fable 5.2", null),
};

export interface TierSettings {
  model: string;
  effort: Effort;
  thinking: ThinkingMode;
  display: ThinkingDisplay;
  /** The window compaction plans around, in tokens; null: as before (learned, listed by the provider, or the config). */
  contextWindow: number | null;
  maxOutputTokens: number;
  /** Compact a bot's history once it fills this share of the window (percent). */
  compactAtPct: number;
}

export interface RunDefaults {
  /** USD a background run may spend when nothing else is said; null: RUN_BUDGET_USD (or $2). */
  budgetUsd: number | null;
  /** Steps a background run may take; null: RUN_MAX_TURNS (or 300). */
  maxTurns: number | null;
}

export interface ModelSettings {
  tiers: Record<Mode, TierSettings>;
  run: RunDefaults;
}

/** What a chat may change for one tier, on top of the owner's settings. */
export interface TierOverride {
  effort?: Effort;
  thinking?: ThinkingMode;
  display?: ThinkingDisplay;
  maxOutputTokens?: number;
}
export type ChatTuning = Partial<Record<Mode, TierOverride>>;

export const TIERS: Mode[] = ["fast", "build", "deep"];

/** Exactly what Forge did before these settings existed (chatlane.ts MODE_SETTINGS, models.ts MODES, compact.ts COMPACT_AT). */
export const DEFAULT_SETTINGS: ModelSettings = {
  tiers: {
    fast: { model: "claude-haiku-5-5", effort: "low", thinking: "off", display: "omitted", contextWindow: null, maxOutputTokens: 8_000, compactAtPct: 74 },
    build: { model: "claude-sonnet-5-5", effort: "medium", thinking: "adaptive", display: "omitted", contextWindow: null, maxOutputTokens: 32_000, compactAtPct: 74 },
    deep: { model: "claude-opus-5-5", effort: "high", thinking: "adaptive", display: "summarized", contextWindow: null, maxOutputTokens: 64_000, compactAtPct: 74 },
  },
  run: { budgetUsd: null, maxTurns: null },
};

export const LIMITS = {
  contextWindow: { min: 32_000 },
  maxOutputTokens: { min: 1_024, max: 128_000 },
  compactAtPct: { min: 40, max: 95 },
  budgetUsd: { min: 0.05, max: 50 },
  maxTurns: { min: 5, max: 1000 },
};

const KEY = "model-settings";
const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

class Invalid extends HttpError {
  constructor(message: string) {
    super(400, message);
  }
}
const fail = (m: string): never => {
  throw new Invalid(m);
};

function int(v: unknown, name: string, min: number, max: number): number {
  if (typeof v !== "number" || !Number.isFinite(v) || !Number.isInteger(v)) fail(`${name} must be a whole number`);
  const n = v as number;
  if (n < min || n > max) fail(`${name} must be between ${min} and ${max}`);
  return n;
}

function oneOf<T extends string>(v: unknown, name: string, allowed: readonly T[]): T {
  if (typeof v !== "string" || !allowed.includes(v as T)) fail(`${name} must be one of: ${allowed.join(", ")}`);
  return v as T;
}

/** A tier's effort and thinking together, as the model allows them. */
function checkThinking(t: Pick<TierSettings, "model" | "effort" | "thinking">, where: string): void {
  const m = MODEL_CATALOG[t.model];
  if (!m.efforts.includes(t.effort)) fail(`${where}: ${m.label} doesn't take effort ${t.effort}`);
  if (t.thinking === "off") {
    if (!m.thinkingOff) fail(`${where}: ${m.label} can't turn thinking off; lower the effort instead`);
    if (!OFF_EFFORTS.includes(t.effort)) fail(`${where}: thinking can only be off at effort high or below`);
  }
}

/** One tier's settings from what the app sent (a partial patch on `base`). Throws a 400 on anything wrong. */
export function validateTier(patch: unknown, base: TierSettings, where: string): TierSettings {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) fail(`${where} must be an object`);
  const p = patch as Record<string, unknown>;
  const known = ["model", "effort", "thinking", "display", "contextWindow", "maxOutputTokens", "compactAtPct"];
  for (const k of Object.keys(p)) if (!known.includes(k)) fail(`${where}: unknown setting ${k}`);
  const out: TierSettings = { ...base };
  if (p.model !== undefined) {
    if (typeof p.model !== "string" || !MODEL_CATALOG[p.model]) fail(`${where}: model not allowed: ${String(p.model)}`);
    out.model = p.model as string;
  }
  const m = MODEL_CATALOG[out.model];
  if (p.effort !== undefined) out.effort = oneOf(p.effort, `${where}.effort`, EFFORTS);
  if (p.thinking !== undefined) out.thinking = oneOf(p.thinking, `${where}.thinking`, ["adaptive", "off"] as const);
  if (p.display !== undefined) out.display = oneOf(p.display, `${where}.display`, ["summarized", "omitted"] as const);
  if (p.contextWindow !== undefined) {
    if (p.contextWindow === null) out.contextWindow = null;
    else {
      if (typeof p.contextWindow !== "number" || !Number.isInteger(p.contextWindow)) fail(`${where}.contextWindow must be a whole number of tokens or null`);
      if ((p.contextWindow as number) < LIMITS.contextWindow.min) fail(`${where}.contextWindow must be at least ${LIMITS.contextWindow.min}`);
      // clamped to what the model really takes
      out.contextWindow = Math.min(p.contextWindow as number, m.maxContext);
    }
  } else if (out.contextWindow !== null) out.contextWindow = Math.min(out.contextWindow, m.maxContext);
  if (p.maxOutputTokens !== undefined) out.maxOutputTokens = int(p.maxOutputTokens, `${where}.maxOutputTokens`, LIMITS.maxOutputTokens.min, Math.min(LIMITS.maxOutputTokens.max, m.maxOutput));
  if (p.compactAtPct !== undefined) out.compactAtPct = int(p.compactAtPct, `${where}.compactAtPct`, LIMITS.compactAtPct.min, LIMITS.compactAtPct.max);
  checkThinking(out, where);
  return out;
}

export function validateRun(patch: unknown, base: RunDefaults): RunDefaults {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) fail("run must be an object");
  const p = patch as Record<string, unknown>;
  for (const k of Object.keys(p)) if (k !== "budgetUsd" && k !== "maxTurns") fail(`run: unknown setting ${k}`);
  const out = { ...base };
  if (p.budgetUsd !== undefined) {
    if (p.budgetUsd === null) out.budgetUsd = null;
    else {
      if (typeof p.budgetUsd !== "number" || !Number.isFinite(p.budgetUsd)) fail("run.budgetUsd must be a number or null");
      if ((p.budgetUsd as number) < LIMITS.budgetUsd.min || (p.budgetUsd as number) > LIMITS.budgetUsd.max) fail(`run.budgetUsd must be between ${LIMITS.budgetUsd.min} and ${LIMITS.budgetUsd.max}`);
      out.budgetUsd = Math.round((p.budgetUsd as number) * 100) / 100;
    }
  }
  if (p.maxTurns !== undefined) out.maxTurns = p.maxTurns === null ? null : int(p.maxTurns, "run.maxTurns", LIMITS.maxTurns.min, LIMITS.maxTurns.max);
  return out;
}

/** The whole settings object from a patch: `{tiers?: {fast?: {...}}, run?: {...}}`. */
export function validateSettings(patch: unknown, base: ModelSettings): ModelSettings {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) fail("settings must be an object");
  const p = patch as Record<string, unknown>;
  for (const k of Object.keys(p)) if (k !== "tiers" && k !== "run") fail(`unknown setting ${k}`);
  const out = clone(base);
  if (p.tiers !== undefined) {
    if (!p.tiers || typeof p.tiers !== "object" || Array.isArray(p.tiers)) fail("tiers must be an object");
    for (const [k, v] of Object.entries(p.tiers as Record<string, unknown>)) {
      if (!TIERS.includes(k as Mode)) fail(`unknown tier ${k}`);
      out.tiers[k as Mode] = validateTier(v, out.tiers[k as Mode], k);
    }
  }
  if (p.run !== undefined) out.run = validateRun(p.run, out.run);
  return out;
}

/** A chat's override for its tiers. Each field is checked against the tier it changes (as the owner set it). */
export function validateChatTuning(patch: unknown, s: ModelSettings): ChatTuning {
  if (patch === null) return {};
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) fail("tuning must be an object");
  const out: ChatTuning = {};
  for (const [k, v] of Object.entries(patch as Record<string, unknown>)) {
    if (!TIERS.includes(k as Mode)) fail(`unknown tier ${k}`);
    if (v === null) continue;
    if (!v || typeof v !== "object" || Array.isArray(v)) fail(`${k} must be an object`);
    const o = v as Record<string, unknown>;
    for (const f of Object.keys(o)) if (!["effort", "thinking", "display", "maxOutputTokens"].includes(f)) fail(`${k}: a chat can't change ${f}`);
    const t: TierOverride = {};
    if (o.effort !== undefined) t.effort = oneOf(o.effort, `${k}.effort`, EFFORTS);
    if (o.thinking !== undefined) t.thinking = oneOf(o.thinking, `${k}.thinking`, ["adaptive", "off"] as const);
    if (o.display !== undefined) t.display = oneOf(o.display, `${k}.display`, ["summarized", "omitted"] as const);
    if (o.maxOutputTokens !== undefined) t.maxOutputTokens = int(o.maxOutputTokens, `${k}.maxOutputTokens`, LIMITS.maxOutputTokens.min, MODEL_CATALOG[s.tiers[k as Mode].model].maxOutput);
    checkThinking({ ...s.tiers[k as Mode], ...t }, `${k}`);
    if (Object.keys(t).length) out[k as Mode] = t;
  }
  return out;
}

/** Stored settings merged on the defaults; a stored value that no longer validates falls back to the default. */
function fromStored(raw: string | null): ModelSettings {
  const out = clone(DEFAULT_SETTINGS);
  if (!raw) return out;
  let stored: Partial<ModelSettings>;
  try {
    stored = JSON.parse(raw) as Partial<ModelSettings>;
  } catch {
    return out;
  }
  for (const t of TIERS) {
    const v = stored.tiers?.[t];
    if (!v) continue;
    try {
      out.tiers[t] = validateTier(v, out.tiers[t], t);
    } catch {
      /* keep the default */
    }
  }
  try {
    if (stored.run) out.run = validateRun(stored.run, out.run);
  } catch {
    /* keep the default */
  }
  return out;
}

let current: ModelSettings = clone(DEFAULT_SETTINGS);

/** The tier map in models.ts follows the settings: every caller that names a tier's model gets the new one. */
function apply(s: ModelSettings): void {
  current = s;
  for (const t of TIERS) {
    MODES[t].model = s.tiers[t].model;
    MODES[t].effort = s.tiers[t].effort;
  }
  ALLOWED_MODELS.clear();
  for (const t of TIERS) ALLOWED_MODELS.add(s.tiers[t].model);
}

/** Read the settings now (each run start and chat turn does), and make them the ones in effect. */
export async function loadModelSettings(db: Db): Promise<ModelSettings> {
  const s = fromStored(await kvGet(db, KEY));
  apply(s);
  return clone(s);
}

/** The settings last read (for synchronous callers; loadModelSettings refreshes them). */
export function currentModelSettings(): ModelSettings {
  return current;
}

export async function saveModelSettings(db: Db, s: ModelSettings): Promise<ModelSettings> {
  // only what differs from the defaults is stored, so a later change of default reaches untouched settings
  const diff: { tiers?: Partial<Record<Mode, Partial<TierSettings>>>; run?: Partial<RunDefaults> } = {};
  for (const t of TIERS) {
    const d: Partial<TierSettings> = {};
    for (const [k, v] of Object.entries(s.tiers[t]) as [keyof TierSettings, unknown][]) if (v !== DEFAULT_SETTINGS.tiers[t][k]) (d as Record<string, unknown>)[k] = v;
    if (Object.keys(d).length) (diff.tiers ??= {})[t] = d;
  }
  const r: Partial<RunDefaults> = {};
  if (s.run.budgetUsd !== DEFAULT_SETTINGS.run.budgetUsd) r.budgetUsd = s.run.budgetUsd;
  if (s.run.maxTurns !== DEFAULT_SETTINGS.run.maxTurns) r.maxTurns = s.run.maxTurns;
  if (Object.keys(r).length) diff.run = r;
  await kvSet(db, KEY, JSON.stringify(diff));
  return loadModelSettings(db);
}

/** What changed between two settings, for the audit log: `{"deep.effort": ["high", "max"]}`. */
export function settingsDiff(a: ModelSettings, b: ModelSettings): Record<string, [unknown, unknown]> {
  const out: Record<string, [unknown, unknown]> = {};
  for (const t of TIERS) for (const k of Object.keys(b.tiers[t]) as (keyof TierSettings)[]) if (a.tiers[t][k] !== b.tiers[t][k]) out[`${t}.${k}`] = [a.tiers[t][k], b.tiers[t][k]];
  for (const k of ["budgetUsd", "maxTurns"] as const) if (a.run[k] !== b.run[k]) out[`run.${k}`] = [a.run[k], b.run[k]];
  return out;
}

/** Whether the owner changed this field of the tier from its default (places Forge never tuned before only change then). */
export function customized(s: ModelSettings, tier: Mode, field: keyof TierSettings): boolean {
  return s.tiers[tier][field] !== DEFAULT_SETTINGS.tiers[tier][field];
}

// ---------- effective values ----------

export interface EffectiveTier extends TierSettings {
  tier: Mode;
  /** Fields a chat override changed. */
  overridden: (keyof TierOverride)[];
}

/** A tier's settings with a chat's override on top (an override the tier no longer allows is ignored). */
export function effectiveTier(s: ModelSettings, tier: Mode, tuning?: ChatTuning | null): EffectiveTier {
  const base = s.tiers[tier];
  const o = tuning?.[tier];
  const out: EffectiveTier = { ...base, tier, overridden: [] };
  if (!o) return out;
  const next = { ...base, ...o };
  try {
    checkThinking(next, tier);
  } catch {
    return out;
  }
  if (o.maxOutputTokens !== undefined && o.maxOutputTokens > MODEL_CATALOG[base.model].maxOutput) return out;
  Object.assign(out, o);
  out.overridden = Object.keys(o) as (keyof TierOverride)[];
  return out;
}

/** The request's `thinking` field for a tier, or undefined to leave it out. */
export function thinkingParam(t: Pick<TierSettings, "model" | "thinking" | "display">): Record<string, unknown> | undefined {
  if (t.thinking === "off") {
    const off = MODEL_CATALOG[t.model]?.thinkingOff;
    return off ? { type: off } : undefined;
  }
  return t.display === "summarized" ? { type: "adaptive", display: "summarized" } : { type: "adaptive" };
}

/** A tier's window if the owner set one: when one model serves several tiers, the smallest. */
export function configuredTierWindow(model: string, s: ModelSettings = current): number | null {
  const set = TIERS.filter((t) => s.tiers[t].model === model && s.tiers[t].contextWindow).map((t) => s.tiers[t].contextWindow as number);
  return set.length ? Math.min(...set) : null;
}

/** The compaction share for a model's tiers (the earliest when several tiers share the model). */
export function compactShare(model: string, s: ModelSettings = current): number | undefined {
  const set = TIERS.filter((t) => s.tiers[t].model === model).map((t) => s.tiers[t].compactAtPct);
  return set.length ? Math.min(...set) / 100 : undefined;
}

/** The highest reply limit any tier allows (the proxy's cap never goes below its old 64k). */
export function maxOutputCap(s: ModelSettings = current): number {
  return Math.max(64_000, ...TIERS.map((t) => s.tiers[t].maxOutputTokens));
}

// ---------- direct model calls (architect, builder, grader, coach, reviewer, master, compaction) ----------

export interface CallRole {
  tier: Mode;
  maxTokens: number;
  effort?: Effort;
}

/**
 * The model fields of one direct call. The tier's model always applies. The call keeps its own reply limit,
 * effort and (absent) thinking field as before, unless the owner changed that setting for the tier: then the
 * tier's value applies (the reply limit as a cap, so a short call stays short).
 */
export function callParams(role: CallRole, s: ModelSettings = current): { model: string; max_tokens: number; output_config?: { effort: Effort }; thinking?: Record<string, unknown> } {
  const t = s.tiers[role.tier];
  const out: { model: string; max_tokens: number; output_config?: { effort: Effort }; thinking?: Record<string, unknown> } = {
    model: t.model,
    max_tokens: customized(s, role.tier, "maxOutputTokens") ? Math.min(role.maxTokens, t.maxOutputTokens) : role.maxTokens,
  };
  const effort = customized(s, role.tier, "effort") ? t.effort : role.effort;
  if (effort) out.output_config = { effort };
  if (customized(s, role.tier, "thinking") || customized(s, role.tier, "display")) {
    // a call whose effort stays above high can't have thinking off: it keeps adaptive
    const off = t.thinking === "off" && (!effort || OFF_EFFORTS.includes(effort));
    out.thinking = thinkingParam({ ...t, thinking: off ? "off" : "adaptive" });
  }
  return out;
}

/** The same, with the settings read now. */
export async function loadCallParams(db: Db, role: CallRole): Promise<ReturnType<typeof callParams>> {
  return callParams(role, await loadModelSettings(db));
}

/** What the run is told about its model (with the budget note). */
export function modelNote(t: EffectiveTier, maxTurns: number): string {
  const m = MODEL_CATALOG[t.model];
  const ctx = t.contextWindow ? `${Math.round(t.contextWindow / 1000)}K tokens` : "the model's full window";
  return `You run on ${m?.label ?? t.model} at effort ${t.effort}, thinking ${t.thinking === "off" ? "off" : "adaptive"}, with ${ctx} of context (history is compacted at about ${t.compactAtPct}%), and up to ${maxTurns} steps in this run.`;
}

/** What the app shows: the settings, the defaults, and what each model allows. */
export function settingsView(s: ModelSettings, env: { RUN_BUDGET_USD?: string; RUN_MAX_TURNS?: string }, effective: { budgetUsd: number; maxTurns: number }) {
  return {
    settings: s,
    defaults: DEFAULT_SETTINGS,
    effective: { run: effective },
    models: Object.values(MODEL_CATALOG),
    limits: LIMITS,
    env: { budgetUsd: env.RUN_BUDGET_USD ?? null, maxTurns: env.RUN_MAX_TURNS ?? null },
  };
}
