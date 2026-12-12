import { useQuery } from "@tanstack/react-query";
import { Clock, Copy, HeartPulse, Pause, Play, Plus, RotateCw, Target, Trash2, Webhook, Zap } from "lucide-react";
import { useState } from "react";
import { del, enc, get, patch, post, put, timeZone } from "../api.ts";
import { qc } from "../queries.ts";
import type { Goal, Routine, Trigger } from "../types.ts";
import { Act, Empty, Field, Loading, Modal, Page, Seg, StatusPill, ago, toast, toastError } from "../ui/kit.tsx";
import { DropTextarea } from "../ui/drop.tsx";

// ---------- schedules, heartbeat, triggers ----------

export function Automations({ chatId }: { chatId: string }) {
  return (
    <Page title="Automations" back={`/chats/${chatId}`} heading={<p className="lead-text">Ways this team works without you asking: a regular check-in, scheduled jobs, and web addresses other services can call.</p>}>
      <Heartbeat chatId={chatId} />
      <Schedules chatId={chatId} />
      <Triggers chatId={chatId} />
    </Page>
  );
}

const CRON_PRESETS = [
  { label: "Every morning (9:00)", cron: "0 9 * * *" },
  { label: "Weekdays 9:00", cron: "0 9 * * 1-5" },
  { label: "Every hour", cron: "0 * * * *" },
  { label: "Mondays 9:00", cron: "0 9 * * 1" },
];

function Schedules({ chatId }: { chatId: string }) {
  const q = useQuery({ queryKey: ["routines", chatId], queryFn: () => get<(Routine & { upcoming: string[] })[]>(`/routines?chatId=${enc(chatId)}`) });
  const [add, setAdd] = useState(false);
  const list = (q.data ?? []).filter((r) => r.created_by !== "heartbeat");
  const refresh = () => qc.invalidateQueries({ queryKey: ["routines", chatId] });
  return (
    <>
      <div className="section-title">
        <h2>
          <Clock /> Schedules
        </h2>
        <button className="btn sm" onClick={() => setAdd(true)}>
          <Plus /> Add
        </button>
      </div>
      {q.isLoading ? (
        <Loading error={q.error} />
      ) : !list.length ? (
        <p className="muted small" style={{ margin: 0 }}>Nothing scheduled yet. Bots can also schedule their own follow-ups.</p>
      ) : (
        <div className="list">
          {list.map((r) => (
            <div key={r.id} className="item wrap">
              <span className="main-col">
                <span className="t">
                  {r.name} {r.paused ? <span className="pill">Paused</span> : null}
                </span>
                <span className="s">
                  {r.run_at ? `Once, ${new Date(r.run_at).toLocaleString()}` : <span className="mono">{r.cron}</span>} · by {r.created_by === "user" ? "you" : r.created_by === "agent" ? "a bot" : r.created_by}
                  {r.upcoming?.[0] && !r.paused ? ` · next ${ago(r.upcoming[0])}` : ""}
                </span>
              </span>
              <span className="acts">
                <Act className="btn sm" onClick={() => post(`/routines/${enc(r.id)}/run`).then(() => toast("Started"))}>
                  <Play /> Run now
                </Act>
                <Act className="icon sm" title={r.paused ? "Resume" : "Pause"} onClick={() => patch(`/routines/${enc(r.id)}`, { paused: !r.paused }).then(refresh)}>
                  {r.paused ? <Play /> : <Pause />}
                </Act>
                <Act className="icon sm" title="Delete" confirm={`Delete "${r.name}"?`} onClick={() => del(`/routines/${enc(r.id)}`).then(refresh)}>
                  <Trash2 />
                </Act>
              </span>
            </div>
          ))}
        </div>
      )}
      {add && <AddSchedule chatId={chatId} onClose={() => (setAdd(false), void refresh())} />}
    </>
  );
}

function AddSchedule({ chatId, onClose }: { chatId: string; onClose: () => void }) {
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [cron, setCron] = useState("0 9 * * *");
  const [cont, setCont] = useState(true);
  return (
    <Modal title="New schedule" onClose={onClose}>
      <div className="stack">
        <Field label="Name">
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Morning check" />
        </Field>
        <Field label="What should the team do?">
          <DropTextarea className="input" rows={4} value={prompt} onChange={setPrompt} />
        </Field>
        <div className="examples">
          {CRON_PRESETS.map((p) => (
            <button key={p.cron} type="button" className="chip" aria-pressed={cron === p.cron} style={cron === p.cron ? { borderColor: "var(--ember)", background: "var(--ember-soft)" } : undefined} onClick={() => setCron(p.cron)}>
              {p.label}
            </button>
          ))}
        </div>
        <Field label="Cron (minute hour day month weekday)" hint={`In your time zone, ${timeZone()}.`}>
          <input className="input mono" value={cron} onChange={(e) => setCron(e.target.value)} />
        </Field>
        <label className="check">
          <input type="checkbox" className="switch" checked={cont} onChange={(e) => setCont(e.target.checked)} /> Remember the previous run
        </label>
        <div className="row end">
          <Act
            className="btn primary"
            disabled={!name.trim() || !prompt.trim()}
            onClick={async () => {
              await post("/routines", { chatId, name: name.trim(), prompt: prompt.trim(), cron: cron.trim(), timezone: timeZone(), continueThread: cont });
              onClose();
            }}
          >
            Save
          </Act>
        </div>
      </div>
    </Modal>
  );
}

function Heartbeat({ chatId }: { chatId: string }) {
  const q = useQuery({ queryKey: ["heartbeat", chatId], queryFn: () => get<{ every: string; activeStart?: number | null; activeEnd?: number | null; upcoming: string[]; lastRun?: { id: string; status: string; at: string; quiet: boolean } }>(`/chats/${enc(chatId)}/heartbeat`) });
  const [edit, setEdit] = useState(false);
  if (q.isLoading || !q.data) return <Loading error={q.error} />;
  const h = q.data;
  const set = async (p: Record<string, unknown>) => {
    await put(`/chats/${enc(chatId)}/heartbeat`, { every: h.every, activeStart: h.activeStart ?? null, activeEnd: h.activeEnd ?? null, timezone: timeZone(), ...p });
    await q.refetch();
  };
  return (
    <>
      <div className="section-title">
        <h2>
          <HeartPulse /> Heartbeat
        </h2>
      </div>
      <div className="card stack">
        <div className="muted small">The team checks in on its own, works through its checklist, and stays quiet when nothing needs doing.</div>
        <div className="row">
          <Seg value={h.every} onChange={(every) => void set({ every }).catch(toastError)} options={[{ value: "off", label: "Off" }, { value: "30m", label: "30m" }, { value: "1h", label: "1h" }, { value: "4h", label: "4h" }]} />
          {h.every !== "off" && (
            <label className="check small">
              <input type="checkbox" className="switch" checked={h.activeStart != null} onChange={(e) => void set(e.target.checked ? { activeStart: 8, activeEnd: 22 } : { activeStart: null, activeEnd: null })} /> Only 8:00–22:00
            </label>
          )}
          <span className="grow" />
          <button className="btn sm" onClick={() => setEdit(true)}>
            Edit checklist
          </button>
        </div>
        {h.every !== "off" && (
          <div className="small muted">
            {h.upcoming[0] && `Next ${ago(h.upcoming[0])}. `}
            {h.lastRun && `Last: ${h.lastRun.quiet ? "nothing needed" : h.lastRun.status} ${ago(h.lastRun.at)}.`}
          </div>
        )}
      </div>
      {edit && <Checklist chatId={chatId} onClose={() => setEdit(false)} />}
    </>
  );
}

function Checklist({ chatId, onClose }: { chatId: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["checklist", chatId], queryFn: () => get<{ content: string }>(`/chats/${enc(chatId)}/heartbeat/checklist`) });
  const [text, setText] = useState<string | null>(null);
  return (
    <Modal title="HEARTBEAT.md" onClose={onClose}>
      {q.isLoading ? (
        <Loading error={q.error} />
      ) : (
        <div className="stack">
          <textarea className="input mono" rows={16} value={text ?? q.data?.content ?? ""} onChange={(e) => setText(e.target.value)} />
          <div className="row end">
            <Act
              className="btn primary"
              onClick={async () => {
                await put(`/chats/${enc(chatId)}/heartbeat/checklist`, { content: text ?? q.data?.content ?? "" });
                toast("Saved");
                onClose();
              }}
            >
              Save
            </Act>
          </div>
        </div>
      )}
    </Modal>
  );
}

function Triggers({ chatId }: { chatId: string }) {
  const q = useQuery({ queryKey: ["triggers"], queryFn: () => get<Trigger[]>("/triggers") });
  const [add, setAdd] = useState(false);
  const [secret, setSecret] = useState<{ url: string; secret: string } | null>(null);
  const list = (q.data ?? []).filter((t) => t.chat_id === chatId);
  const refresh = () => qc.invalidateQueries({ queryKey: ["triggers"] });
  return (
    <>
      <div className="section-title">
        <h2>
          <Webhook /> Triggers
        </h2>
        <button className="btn sm" onClick={() => setAdd(true)}>
          <Plus /> Add
        </button>
      </div>
      {!list.length ? (
        <p className="muted small" style={{ margin: 0 }}>A trigger is a web address that starts a run when something calls it: GitHub, a form, a script.</p>
      ) : (
        <div className="list">
          {list.map((t) => (
            <div key={t.id} className="item wrap">
              <span className="main-col">
                <span className="t">
                  {t.name} {!t.enabled && <span className="pill">Paused</span>}
                </span>
                <span className="s mono">{t.url}</span>
                <span className="s">
                  {t.kind === "github" ? "GitHub" : "Any service"} · {t.recent} in the last day
                </span>
              </span>
              <span className="acts">
                <Act className="btn sm" onClick={() => post(`/triggers/${enc(t.id)}/test`).then(() => toast("Test event sent"))}>
                  <Zap /> Test
                </Act>
                <Act className="icon sm" title={t.enabled ? "Pause" : "Resume"} onClick={() => patch(`/triggers/${enc(t.id)}`, { enabled: !t.enabled }).then(refresh)}>
                  {t.enabled ? <Pause /> : <Play />}
                </Act>
                <Act className="icon sm" title="New secret" confirm="Make a new secret? The old one stops working." onClick={async () => setSecret({ url: t.url, secret: (await post<{ secret: string }>(`/triggers/${enc(t.id)}/rotate`)).secret })}>
                  <RotateCw />
                </Act>
                <Act className="icon sm" title="Delete" confirm={`Delete "${t.name}"?`} onClick={() => del(`/triggers/${enc(t.id)}`).then(refresh)}>
                  <Trash2 />
                </Act>
              </span>
            </div>
          ))}
        </div>
      )}
      {add && (
        <AddTrigger
          chatId={chatId}
          onClose={(s) => {
            setAdd(false);
            if (s) setSecret(s);
            void refresh();
          }}
        />
      )}
      {secret && (
        <Modal title="Copy this now" onClose={() => setSecret(null)}>
          <div className="stack">
            <p className="muted small" style={{ margin: 0 }}>
              The secret is shown once. Send it as the <code>X-Forge-Key</code> header, or use it as the GitHub webhook secret.
            </p>
            <Field label="URL">
              <input className="input mono" readOnly value={secret.url} onFocus={(e) => e.target.select()} />
            </Field>
            <Field label="Secret">
              <input className="input mono" readOnly value={secret.secret} onFocus={(e) => e.target.select()} />
            </Field>
            <div className="row end">
              <button className="btn" onClick={() => navigator.clipboard?.writeText(secret.secret).then(() => toast("Copied"))}>
                <Copy /> Copy secret
              </button>
              <button className="btn primary" onClick={() => setSecret(null)}>
                Done
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}

function AddTrigger({ chatId, onClose }: { chatId: string; onClose: (s?: { url: string; secret: string }) => void }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"generic" | "github">("generic");
  const [prompt, setPrompt] = useState("");
  const [events, setEvents] = useState("");
  return (
    <Modal title="New trigger" onClose={() => onClose()}>
      <div className="stack">
        <Field label="Name">
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Seg value={kind} onChange={setKind} options={[{ value: "generic", label: "Any service" }, { value: "github", label: "GitHub" }]} />
        <Field label="What should the team do when it fires?">
          <DropTextarea className="input" rows={4} value={prompt} onChange={setPrompt} placeholder="Review the new pull request and comment on risks." />
        </Field>
        {kind === "github" && (
          <Field label="Events (comma separated, empty for all)">
            <input className="input" value={events} onChange={(e) => setEvents(e.target.value)} placeholder="pull_request, issues" />
          </Field>
        )}
        <div className="row end">
          <Act
            className="btn primary"
            disabled={!name.trim() || !prompt.trim()}
            onClick={async () => {
              const r = await post<{ trigger: Trigger; secret: string }>("/triggers", { chatId, name: name.trim(), kind, prompt: prompt.trim(), events: events.trim() ? events.split(",").map((s) => s.trim()).filter(Boolean) : undefined });
              onClose({ url: r.trigger.url, secret: r.secret });
            }}
          >
            Create
          </Act>
        </div>
      </div>
    </Modal>
  );
}

// ---------- goals ----------

export function Goals({ chatId }: { chatId: string }) {
  const q = useQuery({ queryKey: ["goals", chatId], queryFn: () => get<Goal[]>(`/goals?chatId=${enc(chatId)}`) });
  const [add, setAdd] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["goals", chatId] });
  return (
    <Page
      title="Goals"
      back={`/chats/${chatId}`}
      actions={
        <button className="btn sm primary" onClick={() => setAdd(true)}>
          <Plus /> New goal
        </button>
      }
    >
      {q.isLoading ? (
        <Loading error={q.error} />
      ) : !q.data?.length ? (
        <Empty icon={<Target />} title="No goals yet" action={<button className="btn primary" onClick={() => setAdd(true)}><Plus /> Set a goal</button>}>
          A goal is an outcome with a number the team measures, reviews on a schedule and keeps improving.
        </Empty>
      ) : (
        <div className="stack">
          {q.data.map((g) => (
            <div key={g.id} className="card stack">
              <div className="row">
                <h2 className="grow">{g.title}</h2>
                <StatusPill status={g.status} />
              </div>
              <GoalMeter g={g} />
              <div className="small">
                {g.metric}: <b>{g.value ?? "—"}</b>
                {g.unit ? ` ${g.unit}` : ""}
                {g.target != null && (
                  <span className="muted">
                    {" "}
                    (target {g.direction === "down" ? "≤" : "≥"} {g.target}
                    {g.unit ? ` ${g.unit}` : ""})
                  </span>
                )}
              </div>
              {g.outcome && <div className="muted small">{g.outcome}</div>}
              <div className="row">
                <Act className="btn sm" onClick={() => post(`/goals/${enc(g.id)}/review`).then(() => toast("Review started"))}>
                  Review now
                </Act>
                <Act className="btn sm" onClick={() => patch(`/goals/${enc(g.id)}`, { status: g.status === "paused" ? "active" : "paused" }).then(refresh)}>
                  {g.status === "paused" ? "Resume" : "Pause"}
                </Act>
                <Act className="btn sm danger" confirm="Archive this goal?" onClick={() => patch(`/goals/${enc(g.id)}`, { status: "archived" }).then(refresh)}>
                  Archive
                </Act>
                <button className="btn sm ghost" onClick={() => setOpen(open === g.id ? null : g.id)}>
                  History ({g.history.length})
                </button>
              </div>
              {open === g.id && (
                <table className="grid">
                  <tbody>
                    {g.history.map((h, i) => (
                      <tr key={i}>
                        <td className="muted">{ago(h.at)}</td>
                        <td>
                          <b>{h.value}</b>
                        </td>
                        <td>{h.evidence}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ))}
        </div>
      )}
      {add && <AddGoal chatId={chatId} onClose={() => (setAdd(false), void refresh())} />}
    </Page>
  );
}

function AddGoal({ chatId, onClose }: { chatId: string; onClose: () => void }) {
  const [g, setG] = useState({ title: "", outcome: "", metric: "", unit: "", target: "", direction: "up" as "up" | "down", cadence: "0 9 * * 1" });
  const set = (p: Partial<typeof g>) => setG({ ...g, ...p });
  return (
    <Modal title="New goal" onClose={onClose}>
      <div className="stack">
        <Field label="Goal">
          <input className="input" value={g.title} onChange={(e) => set({ title: e.target.value })} placeholder="Grow newsletter signups" />
        </Field>
        <Field label="Why it matters (optional)">
          <input className="input" value={g.outcome} onChange={(e) => set({ outcome: e.target.value })} />
        </Field>
        <div className="row">
          <div className="grow">
            <Field label="Metric">
              <input className="input" value={g.metric} onChange={(e) => set({ metric: e.target.value })} placeholder="weekly signups" />
            </Field>
          </div>
          <Field label="Unit">
            <input className="input" style={{ width: 90 }} value={g.unit} onChange={(e) => set({ unit: e.target.value })} />
          </Field>
        </div>
        <div className="row">
          <Seg value={g.direction} onChange={(direction) => set({ direction })} options={[{ value: "up", label: "Higher is better" }, { value: "down", label: "Lower is better" }]} />
          <Field label="Target">
            <input className="input" type="number" style={{ width: 110 }} value={g.target} onChange={(e) => set({ target: e.target.value })} />
          </Field>
        </div>
        <Field label="Review cadence (cron)" hint="Default: Mondays at 9:00.">
          <input className="input mono" value={g.cadence} onChange={(e) => set({ cadence: e.target.value })} />
        </Field>
        <div className="row end">
          <Act
            className="btn primary"
            disabled={!g.title.trim() || !g.metric.trim()}
            onClick={async () => {
              await post("/goals", { chatId, title: g.title.trim(), outcome: g.outcome.trim() || undefined, metric: g.metric.trim(), unit: g.unit.trim() || undefined, target: g.target === "" ? null : Number(g.target), direction: g.direction, cadence: g.cadence.trim() || undefined, timezone: timeZone() });
              onClose();
            }}
          >
            Create
          </Act>
        </div>
      </div>
    </Modal>
  );
}

function GoalMeter({ g }: { g: Goal }) {
  if (g.target == null || g.value == null || !g.history.length) return null;
  // History comes newest first; the meter starts from the oldest measurement.
  const first = g.history[g.history.length - 1]?.value ?? 0;
  const span = g.target - first;
  const pct = span === 0 ? 100 : Math.max(0, Math.min(100, ((g.value - first) / span) * 100));
  return (
    <div className={`meter${g.status === "met" ? "" : " hot"}`} aria-label={`${Math.round(pct)}% of the way to the target`}>
      <div style={{ width: `${pct}%` }} />
    </div>
  );
}
