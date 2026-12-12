import { useQuery } from "@tanstack/react-query";
import { Cpu, Gauge, RotateCcw, SlidersHorizontal } from "lucide-react";
import { useRef, useState } from "react";
import { enc, get, post, put } from "../api.ts";
import { qc } from "../queries.ts";
import type { Bot } from "../types.ts";
import { Act, Field, Loading, Seg, toast } from "../ui/kit.tsx";

// ---------- types (server modelsettings.ts) ----------

export type Tier = "fast" | "build" | "deep";
export type Effort = "low" | "medium" | "high" | "xhigh" | "max";
export type ThinkingMode = "adaptive" | "off";
export type ThinkingDisplay = "summarized" | "omitted";

export interface TierSettings {
  model: string;
  effort: Effort;
  thinking: ThinkingMode;
  display: ThinkingDisplay;
  contextWindow: number | null;
  maxOutputTokens: number;
  compactAtPct: number;
}
export interface ModelSettings {
  tiers: Record<Tier, TierSettings>;
  run: { budgetUsd: number | null; maxTurns: number | null };
}
export interface ModelSpec {
  id: string;
  label: string;
  maxContext: number;
  maxOutput: number;
  efforts: Effort[];
  thinkingOff: "disabled" | "between_tools" | null;
  thinkingCap: boolean;
}
export interface ModelSettingsView {
  settings: ModelSettings;
  defaults: ModelSettings;
  effective: { run: { budgetUsd: number; maxTurns: number } };
  models: ModelSpec[];
  limits: { contextWindow: { min: number }; maxOutputTokens: { min: number; max: number }; compactAtPct: { min: number; max: number }; budgetUsd: { min: number; max: number }; maxTurns: { min: number; max: number } };
  env: { budgetUsd: string | null; maxTurns: string | null };
}
export interface TierOverride {
  effort?: Effort;
  thinking?: ThinkingMode;
  display?: ThinkingDisplay;
  maxOutputTokens?: number;
}
export type ChatTuning = Partial<Record<Tier, TierOverride>>;
interface ChatTuningView {
  tuning: ChatTuning;
  effective: Record<Tier, TierSettings & { tier: Tier; overridden: (keyof TierOverride)[] }>;
}

export const TIERS: { id: Tier; name: string; what: string }[] = [
  { id: "fast", name: "Fast", what: "Quick replies, the grader and rubric checks" },
  { id: "build", name: "Build", what: "Everyday work, the team builder, the Coach and Auto review" },
  { id: "deep", name: "Deep", what: "Hard problems, the architect and loop mode's Master" },
];
const EFFORTS: Effort[] = ["low", "medium", "high", "xhigh", "max"];
const OFF_EFFORTS: Effort[] = ["low", "medium", "high"];
const WINDOWS = [128_000, 200_000, 400_000, 600_000, 800_000, 1_000_000];

export const tokens = (n: number) => (n >= 1_000_000 ? `${n / 1_000_000}M` : `${Math.round(n / 1000)}K`);
const modelLabel = (models: ModelSpec[], id: string) => models.find((m) => m.id === id)?.label ?? id;
const thinkingLabel = (t: Pick<TierSettings, "thinking" | "display">) => (t.thinking === "off" ? "Thinking off" : t.display === "summarized" ? "Thinking adaptive, shown" : "Thinking adaptive");
const differs = (a: TierSettings, b: TierSettings) => (Object.keys(a) as (keyof TierSettings)[]).some((k) => a[k] !== b[k]);

export const useModelSettings = () => useQuery({ queryKey: ["model-settings"], queryFn: () => get<ModelSettingsView>("/settings/models") });

// ---------- Settings → Models ----------

export function ModelSettingsSection() {
  const q = useModelSettings();
  return (
    <>
      <div className="section-title">
        <h2>
          <Cpu /> Models
        </h2>
        {q.data && (
          <Act className="btn sm" confirm="Put every tier and the run defaults back to Forge's defaults?" onClick={() => post<ModelSettingsView>("/settings/models/reset", {}).then((v) => (qc.setQueryData(["model-settings"], v), toast("Back to the defaults")))}>
            <RotateCcw /> Reset all
          </Act>
        )}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Each bot runs on a tier. Here you choose the Claude model behind each tier, how hard it thinks, how much context it plans around and how long a reply may be. New values apply from the next reply or run.
      </p>
      {!q.data ? (
        <Loading error={q.error} />
      ) : (
        <div className="models-grid">
          {TIERS.map((t) => (
            <TierCard key={t.id} tier={t} view={q.data} />
          ))}
          <RunDefaults view={q.data} />
        </div>
      )}
    </>
  );
}

function TierCard({ tier, view }: { tier: (typeof TIERS)[number]; view: ModelSettingsView }) {
  const cur = view.settings.tiers[tier.id];
  const def = view.defaults.tiers[tier.id];
  const [draft, setDraft] = useState<TierSettings | null>(null);
  const changed = differs(cur, def);
  return (
    <div className={`card stack tier-card${draft ? " editing" : ""}`} data-tier={tier.id}>
      <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
        <div className="grow" style={{ display: "grid", gap: 3 }}>
          <b className="tier-name">
            {tier.name} <span className="muted small" style={{ fontWeight: 450 }}>{modelLabel(view.models, cur.model)}</span>
          </b>
          <span className="muted small">{tier.what}</span>
        </div>
        {changed && <span className="pill ember">Changed</span>}
      </div>
      {!draft ? (
        <>
          <div className="tier-facts">
            <span>
              <i>Effort</i> {cur.effort}
            </span>
            <span>
              <i>Thinking</i> {cur.thinking === "off" ? "off" : cur.display === "summarized" ? "adaptive, shown" : "adaptive"}
            </span>
            <span>
              <i>Context</i> {cur.contextWindow ? tokens(cur.contextWindow) : "auto"}
            </span>
            <span>
              <i>Max reply</i> {tokens(cur.maxOutputTokens)}
            </span>
            <span>
              <i>Compacts at</i> {cur.compactAtPct}%
            </span>
          </div>
          <div className="row">
            <button className="btn sm" onClick={() => setDraft({ ...cur })}>
              <SlidersHorizontal /> Tune
            </button>
            {changed && (
              <Act className="btn sm" onClick={() => post<ModelSettingsView>("/settings/models/reset", { tier: tier.id }).then((v) => (qc.setQueryData(["model-settings"], v), toast(`${tier.name} is back to its defaults`)))}>
                <RotateCcw /> Reset to default
              </Act>
            )}
          </div>
        </>
      ) : (
        <TierEditor tier={tier} view={view} draft={draft} setDraft={setDraft} def={def} />
      )}
    </div>
  );
}

function TierEditor({ tier, view, draft, setDraft, def }: { tier: (typeof TIERS)[number]; view: ModelSettingsView; draft: TierSettings; setDraft: (d: TierSettings | null) => void; def: TierSettings }) {
  const spec = view.models.find((m) => m.id === draft.model) ?? view.models[0];
  const canOff = !!spec.thinkingOff;
  const set = (p: Partial<TierSettings>) => {
    const next = { ...draft, ...p };
    const m = view.models.find((x) => x.id === next.model) ?? spec;
    // keep the draft valid as the model changes: off only where the model allows it, at effort high or below
    if (!m.thinkingOff && next.thinking === "off") next.thinking = "adaptive";
    if (next.thinking === "off" && !OFF_EFFORTS.includes(next.effort)) next.effort = "high";
    if (next.contextWindow && next.contextWindow > m.maxContext) next.contextWindow = m.maxContext;
    if (next.maxOutputTokens > m.maxOutput) next.maxOutputTokens = m.maxOutput;
    setDraft(next);
  };
  const save = async () => {
    const v = await put<ModelSettingsView>("/settings/models", { tiers: { [tier.id]: draft } });
    qc.setQueryData(["model-settings"], v);
    setDraft(null);
    toast(`${tier.name} saved`);
  };
  const lim = view.limits;
  return (
    <div className="stack tier-editor">
      <Field label="Model" hint={`Default: ${modelLabel(view.models, def.model)}. ${tokens(spec.maxContext)} context, up to ${tokens(spec.maxOutput)} per reply.`}>
        <select className="input" value={draft.model} onChange={(e) => set({ model: e.target.value })} aria-label={`${tier.name} model`}>
          {view.models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
      </Field>
      <Field
        label="Thinking"
        hint={
          canOff
            ? `Default: ${thinkingLabel(def)}. Off ${spec.thinkingOff === "between_tools" ? "(between tools only)" : ""} needs effort high or below.`
            : `${spec.label} always thinks; lower the effort to make it think less. Default: ${thinkingLabel(def)}.`
        }
      >
        <Seg<ThinkingMode>
          value={draft.thinking}
          onChange={(v) => (v === "off" && !canOff ? toast(`${spec.label} can't turn thinking off`) : set({ thinking: v }))}
          options={canOff ? [{ value: "adaptive", label: "Adaptive" }, { value: "off", label: "Off" }] : [{ value: "adaptive", label: "Adaptive (always on)" }]}
        />
      </Field>
      <Field label="Effort" hint={`How hard it works on each reply: depth of thinking, tool calls and length. Default: ${def.effort}.`}>
        <Seg<Effort>
          value={draft.effort}
          onChange={(v) => (draft.thinking === "off" && !OFF_EFFORTS.includes(v) ? toast("With thinking off, effort can be at most high") : set({ effort: v }))}
          options={EFFORTS.filter((e) => spec.efforts.includes(e)).map((e) => ({ value: e, label: draft.thinking === "off" && !OFF_EFFORTS.includes(e) ? `${e} ·` : e }))}
        />
      </Field>
      {draft.thinking === "adaptive" && (
        <Field label="Show thinking" hint={`Summarized shows a readable summary of the reasoning in replies; hidden keeps it out. It is billed the same either way. Default: ${def.display === "summarized" ? "summarized" : "hidden"}.`}>
          <Seg<ThinkingDisplay> value={draft.display} onChange={(v) => set({ display: v })} options={[{ value: "summarized", label: "Summarized" }, { value: "omitted", label: "Hidden" }]} />
        </Field>
      )}
      <Field label="Thinking token cap" hint="Claude 5 models don't take a thinking-token budget (the API refuses budget_tokens). Effort is how you limit thinking.">
        <input className="input" value="Not available on Claude 5 models" disabled aria-label="Thinking token cap" />
      </Field>
      <Field label="Context window" hint={`What a bot's history is fitted into before older turns are summarized. Auto uses what the provider reports (${tokens(spec.maxContext)} for ${spec.label}). Default: auto.`}>
        <select className="input" value={draft.contextWindow ?? ""} onChange={(e) => set({ contextWindow: e.target.value ? Number(e.target.value) : null })} aria-label={`${tier.name} context window`}>
          <option value="">Auto</option>
          {WINDOWS.filter((w) => w <= spec.maxContext && w >= lim.contextWindow.min).map((w) => (
            <option key={w} value={w}>
              {tokens(w)} tokens{w === spec.maxContext ? " (the model's maximum)" : ""}
            </option>
          ))}
        </select>
      </Field>
      <Field label={`Max reply: ${draft.maxOutputTokens.toLocaleString()} tokens`} hint={`The longest one reply may be. Default: ${def.maxOutputTokens.toLocaleString()}.`}>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input className="grow range" type="range" min={lim.maxOutputTokens.min} max={spec.maxOutput} step={1024} value={draft.maxOutputTokens} onChange={(e) => set({ maxOutputTokens: Number(e.target.value) })} aria-label={`${tier.name} max reply tokens`} />
          <input className="input" style={{ width: 110 }} type="number" min={lim.maxOutputTokens.min} max={spec.maxOutput} value={draft.maxOutputTokens} onChange={(e) => set({ maxOutputTokens: Math.round(Number(e.target.value) || 0) })} aria-label={`${tier.name} max reply tokens (number)`} />
        </div>
      </Field>
      <Field label={`Compact at ${draft.compactAtPct}% of the window`} hint={`When a bot's history passes this share of the window, its older turns are summarized. Default: ${def.compactAtPct}%.`}>
        <input className="range" type="range" min={lim.compactAtPct.min} max={lim.compactAtPct.max} value={draft.compactAtPct} onChange={(e) => set({ compactAtPct: Number(e.target.value) })} aria-label={`${tier.name} compaction point`} />
      </Field>
      <div className="row">
        <Act className="btn primary sm" onClick={save}>
          Save {tier.name}
        </Act>
        <button className="btn sm" onClick={() => setDraft(null)}>
          Cancel
        </button>
        <span className="grow" />
        <button className="btn sm" onClick={() => setDraft({ ...def })} title="Fill in the defaults (save to apply)">
          <RotateCcw /> Defaults
        </button>
      </div>
    </div>
  );
}

function RunDefaults({ view }: { view: ModelSettingsView }) {
  const r = view.settings.run;
  const [budget, setBudget] = useState(r.budgetUsd == null ? "" : String(r.budgetUsd));
  const [turns, setTurns] = useState(r.maxTurns == null ? "" : String(r.maxTurns));
  const changed = r.budgetUsd !== null || r.maxTurns !== null;
  const save = async () => {
    const b = budget.trim() === "" ? null : Number(budget);
    const t = turns.trim() === "" ? null : Number(turns);
    const v = await put<ModelSettingsView>("/settings/models", { run: { budgetUsd: b, maxTurns: t } });
    qc.setQueryData(["model-settings"], v);
    toast("Run defaults saved");
  };
  return (
    <div className="card stack tier-card" data-tier="run">
      <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
        <div className="grow" style={{ display: "grid", gap: 3 }}>
          <b className="tier-name">
            <Gauge style={{ width: 16, height: 16, verticalAlign: -3 }} /> Background runs
          </b>
          <span className="muted small">
            Now: {`$${view.effective.run.budgetUsd.toFixed(2)}`} and {view.effective.run.maxTurns} steps per run, unless a run is given its own budget.
          </span>
        </div>
        {changed && <span className="pill ember">Changed</span>}
      </div>
      <div className="row" style={{ alignItems: "flex-end" }}>
        <Field label="Budget per run $">
          <input className="input" style={{ width: 110 }} type="number" min={view.limits.budgetUsd.min} max={view.limits.budgetUsd.max} step="0.5" value={budget} placeholder={view.env.budgetUsd ?? "2"} onChange={(e) => setBudget(e.target.value)} />
        </Field>
        <Field label="Max steps">
          <input className="input" style={{ width: 110 }} type="number" min={view.limits.maxTurns.min} max={view.limits.maxTurns.max} value={turns} placeholder={view.env.maxTurns ?? "300"} onChange={(e) => setTurns(e.target.value)} />
        </Field>
        <Act className="btn" onClick={save}>
          Save
        </Act>
        {changed && (
          <Act className="btn" onClick={() => post<ModelSettingsView>("/settings/models/reset", { run: true }).then((v) => (qc.setQueryData(["model-settings"], v), setBudget(""), setTurns(""), toast("Run defaults reset")))}>
            <RotateCcw /> Reset
          </Act>
        )}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Empty uses the server's config ({view.env.budgetUsd ? `RUN_BUDGET_USD=${view.env.budgetUsd}` : "$2"}, {view.env.maxTurns ? `RUN_MAX_TURNS=${view.env.maxTurns}` : "300 steps"}). Budget between ${view.limits.budgetUsd.min} and ${view.limits.budgetUsd.max}.
      </p>
    </div>
  );
}

// ---------- a chat's override (Team settings) ----------

export function ChatTuningSection({ chatId, bots }: { chatId: string; bots: Bot[] }) {
  const view = useModelSettings();
  const q = useQuery({ queryKey: ["chat-tuning", chatId], queryFn: () => get<ChatTuningView>(`/chats/${enc(chatId)}/tuning`) });
  const [draft, setDraft] = useState<ChatTuning | null>(null);
  const scrolled = useRef(false);
  if (!view.data || !q.data) return null;
  const tuning = draft ?? q.data.tuning;
  const used = new Set(bots.map((b) => b.mode ?? "build"));
  const tiers = TIERS.filter((t) => used.has(t.id));
  const setField = <K extends keyof TierOverride>(tier: Tier, k: K, v: TierOverride[K] | undefined) => {
    const cur = { ...(tuning[tier] ?? {}) };
    if (v === undefined) delete cur[k];
    else cur[k] = v;
    const next = { ...tuning };
    if (Object.keys(cur).length) next[tier] = cur;
    else delete next[tier];
    setDraft(next);
  };
  const save = async (t: ChatTuning) => {
    const v = await put<ChatTuningView>(`/chats/${enc(chatId)}/tuning`, t);
    qc.setQueryData(["chat-tuning", chatId], v);
    setDraft(null);
    toast(Object.keys(v.tuning).length ? "Saved for this chat" : "This chat uses the tier settings again");
  };
  const any = Object.keys(q.data.tuning).length > 0;
  return (
    <>
      <div className="section-title" id="models" ref={(el) => {
        // the chat menu's "Models in this chat" links here
        if (el && location.hash === "#models" && !scrolled.current) {
          scrolled.current = true;
          el.scrollIntoView({ block: "start" });
        }
      }}>
        <h2>
          <Cpu /> Models in this chat
        </h2>
        {any && <span className="pill ember">Overridden</span>}
      </div>
      <div className="card stack" data-testid="chat-tuning">
        <p className="muted small" style={{ margin: 0 }}>
          Change how this chat's bots think, on top of Settings → Models. Anything left on “Tier” follows the tier.
        </p>
        {tiers.map((t) => {
          const base = view.data.settings.tiers[t.id];
          const spec = view.data.models.find((m) => m.id === base.model);
          const o = tuning[t.id] ?? {};
          const thinking = o.thinking ?? base.thinking;
          const who = bots.filter((b) => (b.mode ?? "build") === t.id).map((b) => b.name).join(", ");
          return (
            <div key={t.id} className="tune-row">
              <div className="small">
                <b>{t.name}</b> <span className="muted">· {spec?.label ?? base.model} · {who}</span>
              </div>
              <div className="tune-fields">
                <label className="field">
                  <span>Effort</span>
                  <select className="input" value={o.effort ?? ""} onChange={(e) => setField(t.id, "effort", (e.target.value || undefined) as Effort | undefined)} aria-label={`${t.name} effort in this chat`}>
                    <option value="">Tier ({base.effort})</option>
                    {EFFORTS.filter((e) => thinking !== "off" || OFF_EFFORTS.includes(e)).map((e) => (
                      <option key={e} value={e}>
                        {e}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>Thinking</span>
                  <select className="input" value={o.thinking ?? ""} onChange={(e) => setField(t.id, "thinking", (e.target.value || undefined) as ThinkingMode | undefined)} aria-label={`${t.name} thinking in this chat`}>
                    <option value="">Tier ({base.thinking})</option>
                    <option value="adaptive">adaptive</option>
                    {spec?.thinkingOff && <option value="off">off</option>}
                  </select>
                </label>
                <label className="field">
                  <span>Show thinking</span>
                  <select className="input" value={o.display ?? ""} onChange={(e) => setField(t.id, "display", (e.target.value || undefined) as ThinkingDisplay | undefined)} aria-label={`${t.name} thinking display in this chat`}>
                    <option value="">Tier ({base.display === "summarized" ? "summarized" : "hidden"})</option>
                    <option value="summarized">summarized</option>
                    <option value="omitted">hidden</option>
                  </select>
                </label>
                <label className="field">
                  <span>Max reply</span>
                  <input
                    className="input"
                    type="number"
                    min={1024}
                    max={spec?.maxOutput ?? 128000}
                    placeholder={String(base.maxOutputTokens)}
                    value={o.maxOutputTokens ?? ""}
                    onChange={(e) => setField(t.id, "maxOutputTokens", e.target.value ? Math.round(Number(e.target.value)) : undefined)}
                    aria-label={`${t.name} max reply in this chat`}
                  />
                </label>
              </div>
            </div>
          );
        })}
        <div className="row">
          <Act className="btn primary sm" onClick={() => save(tuning)} disabled={!draft}>
            Save for this chat
          </Act>
          {any && (
            <Act className="btn sm" onClick={() => save({})}>
              <RotateCcw /> Use the tier settings
            </Act>
          )}
        </div>
      </div>
    </>
  );
}
