import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, ArrowRight, CalendarClock, CheckCircle2, Crown, FileText, HeartPulse, MessageSquareText, Pencil, Plus, RotateCcw, ScrollText, ShieldCheck, Shuffle, Sparkles, Target, Trash2, UserPlus, Wand2, X } from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Link, useLocation, useSearch } from "wouter";
import { type Draft, type DraftMember, type Session, ask, cancel, cronInWords, fromPreset, patch, reset, useSession } from "../architect.ts";
import { enc, get, newId, post, timeZone } from "../api.ts";
import { qc, useBots } from "../queries.ts";
import type { ArchitectPreset, ArchitectQuestion, Bot, Chat, MachinePolicy, Mode, TeamLayout } from "../types.ts";
import { Avatar, hueOf } from "../ui/Avatar.tsx";
import { Bar, Field, Loading, Seg, Spinner, toastError } from "../ui/kit.tsx";
import { DropHint, useTextDrop } from "../ui/drop.tsx";
import { Markdown } from "../ui/Markdown.tsx";

const MAX = 5;

const EXAMPLES = [
  { label: "Launch a newsletter", need: "I want to start a weekly newsletter about indie game development: find stories, write the issues, and keep a consistent voice.", goal: "First three issues drafted and a list of 30 sources" },
  { label: "Fix my web app's bugs", need: "My Next.js app has a backlog of bugs on GitHub. I need someone to reproduce them, fix them with tests, and review each other's changes.", goal: "Close the 10 oldest issues with tested pull requests" },
  { label: "Research a market", need: "I'm thinking of opening a specialty coffee shop. Research the market in my city, competitors, costs and pricing, and challenge my assumptions.", goal: "A go / no-go memo with numbers and sources" },
  { label: "Watch prices every week", need: "Track the prices of the ten products I sell against three competitors every week, check the numbers, and tell me where I should change my price.", goal: "A checked weekly price sheet with what to change" },
];

const REDESIGN_DEFAULT = "Look at how this team has actually been working and redesign it so it works better.";

/** Things people most often want changed, one tap each. */
const NUDGES = ["Fewer bots", "Add someone who checks the work", "Make it cheaper to run", "Let it run without me on a schedule"];

const THINKING = ["Reading what you need", "Tracing one piece of work from start to finish", "Deciding how to split it", "Placing the checks", "Deciding what the team writes down", "Choosing who is needed", "Writing the working agreement", "Weighing other layouts"];

const COST: Record<TeamLayout["cost"], string> = { light: "Light to run", moderate: "Moderate to run", heavy: "Heavy to run" };
const BEAT: Record<string, string> = { "30m": "every 30 minutes", "1h": "every hour", "4h": "every 4 hours" };
const CHANGE: Record<string, string> = { instructions: "instructions", mode: "thinking", webSearch: "web search", machine: "machine access" };

const hueStyle = (m: DraftMember): CSSProperties => ({ "--hue": hueOf(m.existingId ?? m.key) }) as CSSProperties;

/**
 * The team architect. You say what you need; it designs the team layout first (how the work is split, where it
 * is checked, what gets written down, what runs without you) and the bots follow from that. It asks only what
 * would change the design, and you can ask for changes in your own words until it fits.
 */
export function Builder() {
  const teamId = new URLSearchParams(useSearch()).get("team") ?? undefined;
  const key = teamId ?? "new";
  const s = useSession(key);
  const bots = useBots();
  const team = useQuery({ queryKey: ["chat", teamId], queryFn: () => get<Chat>(`/chats/${enc(teamId!)}`), enabled: !!teamId });
  const [, nav] = useLocation();
  const [creating, setCreating] = useState(false);
  const [err, setErr] = useState("");

  if (teamId && team.isLoading) return <Loading />;
  if (teamId && team.error) return <Loading error={team.error} />;

  const d = s.design;
  const start = () => {
    if (!teamId && s.need.trim().length < 8) return;
    if (teamId && !s.need.trim()) patch(key, { need: REDESIGN_DEFAULT });
    void ask(key, { chatId: teamId });
  };

  const create = async () => {
    if (!d) return;
    setErr("");
    if (d.members.some((m) => !m.existingId && (!m.name.trim() || !m.role.trim()))) return setErr("Every new bot needs a name and a role.");
    setCreating(true);
    try {
      const r = await post<{ chatId: string }>("/architect/apply", { chatId: teamId, design: d, enable: s.enable, timezone: timeZone() });
      await Promise.all([qc.invalidateQueries({ queryKey: ["bots"] }), qc.invalidateQueries({ queryKey: ["chats"] }), qc.invalidateQueries({ queryKey: ["chat", r.chatId] }), qc.invalidateQueries({ queryKey: ["memory", r.chatId] })]);
      if (s.kickoff && d.kickoff.trim()) {
        await post(`/chats/${enc(r.chatId)}/messages`, { clientId: newId("kick").replace("_", "-"), text: d.kickoff.trim(), attachments: [] }).catch(toastError);
      }
      reset(key);
      nav(`/chats/${r.chatId}`);
    } catch (e) {
      setErr((e as Error).message);
      setCreating(false);
    }
  };

  const reused = d?.members.filter((m) => m.existingId).length ?? 0;
  const title = teamId ? `Redesign ${team.data?.title ?? "team"}` : "Build a team";
  const back = teamId ? `/chats/${teamId}/settings` : "/";

  return (
    <>
      <Bar title={title} back={back} sub={s.stage === "design" && d ? `${d.layout.shapeName} · ${d.members.length} bot${d.members.length === 1 ? "" : "s"} (${reused} yours, ${d.members.length - reused} new)` : undefined}>
        {s.stage !== "brief" && !s.thinking && (
          <button className="btn ghost sm" onClick={() => reset(key, { need: s.need, goal: s.goal })}>
            <ArrowLeft /> Start over
          </button>
        )}
      </Bar>
      <div className="page forge">
        {s.stage === "brief" || (s.thinking && !d) ? (
          <Brief s={s} sKey={key} team={team.data} onStart={start} />
        ) : s.stage === "questions" && s.step ? (
          <Questions s={s} sKey={key} chatId={teamId} />
        ) : d ? (
          <div className="page-in wide" style={{ paddingBottom: 0 }}>
            <DesignView s={s} d={d} sKey={key} bots={bots.data ?? []} chatId={teamId} />
            <Revise s={s} sKey={key} chatId={teamId} />
            <div className="build-bar">
              {(err || s.error) && <div className="notice error">{err || s.error}</div>}
              <span className="muted small">{teamId ? "The team keeps its chat, its history and what it has written down." : "Nothing is created until you say so."}</span>
              <span className="grow" />
              <button className="btn primary lg" onClick={create} disabled={!d.members.length || creating || s.thinking}>
                {creating ? <Spinner /> : <>{teamId ? "Apply the redesign" : "Create team"} <ArrowRight /></>}
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}

// ---------- 1. the brief ----------

function Brief({ s, sKey, team, onStart }: { s: Session; sKey: string; team?: Chat; onStart: () => void }) {
  const busy = s.thinking;
  const ready = team ? true : s.need.trim().length >= 8;
  const presets = useQuery({ queryKey: ["architect-presets"], queryFn: () => get<ArchitectPreset[]>("/architect/presets"), enabled: !team, staleTime: Infinity });
  const needRef = useRef<HTMLTextAreaElement>(null);
  const drop = useTextDrop(needRef, s.need, (v) => patch(sKey, { need: v }), { disabled: busy, maxLength: 4000 });
  return (
    <div className="forge-hero">
      <div style={{ display: "grid", gap: 12 }}>
        <h1>{team ? "What should change?" : "What should your team get done?"}</h1>
        <p className="lead-text">
          {team
            ? "Say what isn't working, or leave it empty. The architect reads how this team has actually been working (who did the work, what you corrected, what the bots reported) and redesigns the layout from that."
            : "Describe the work in your own words. The architect designs the layout first: how the work is split, where it gets checked, what the team writes down and what runs without you. The bots follow from that."}
        </p>
      </div>
      <form
        className={`ask drop-zone${drop.active ? " drop-on" : ""}`}
        {...drop.props}
        data-testid="brief-drop"
        onSubmit={(e) => {
          e.preventDefault();
          onStart();
        }}
      >
        <DropHint active={drop.active} label="Drop text, a link or a text file" />
        <textarea
          ref={needRef}
          value={s.need}
          onChange={(e) => patch(sKey, { need: e.target.value })}
          placeholder={team ? "e.g. The researcher repeats work that's already done, and I want numbers checked before I see them." : "e.g. I sell handmade ceramics online. I need help writing product pages, answering customer emails and planning a holiday sale."}
          aria-label={team ? "What should change" : "What you need"}
          disabled={busy}
          maxLength={4000}
          autoFocus
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              onStart();
            }
          }}
        />
        {!team && (
          <div className="goal">
            <Target />
            <input value={s.goal} onChange={(e) => patch(sKey, { goal: e.target.value })} placeholder="Goal, if you have one: how you'll know it worked" aria-label="Goal" disabled={busy} maxLength={2000} />
          </div>
        )}
        <div className="foot">
          <span className="muted">
            {busy ? (
              <Thinking since={s.since} />
            ) : (
              <span className="quiet row" style={{ gap: 8 }}>
                <Sparkles style={{ width: 15, height: 15 }} /> {team ? "Nothing changes until you apply it." : "Nothing is created until you say so."}
              </span>
            )}
          </span>
          {busy ? (
            <button type="button" className="btn" onClick={() => cancel(sKey)}>
              Cancel
            </button>
          ) : (
            <button className="btn primary lg" disabled={!ready}>
              <Wand2 /> {team ? "Redesign it" : "Design my team"}
            </button>
          )}
        </div>
      </form>
      {s.error && <div className="notice error" style={{ justifySelf: "start" }}>{s.error}</div>}
      {busy ? (
        <>
          <p className="muted small" style={{ margin: 0 }}>
            A careful design takes a minute or two. You can look at something else in Forge meanwhile; it will be here when you come back.
          </p>
          <div className="lineup" aria-hidden="true">
            {[0, 1, 2].map((i) => (
              <div key={i} className="member ghost">
                <div className="top">
                  <span className="ava" style={{ background: "var(--hover)", boxShadow: "none" }} />
                  <div className="bar-s" style={{ width: "50%" }} />
                </div>
                <div className="bar-s" />
                <div className="bar-s" style={{ width: "70%" }} />
              </div>
            ))}
          </div>
        </>
      ) : (
        !team && (
          <div style={{ display: "grid", gap: 10 }}>
            <span className="muted small">Or start from an example</span>
            <div className="examples">
              {EXAMPLES.map((x) => (
                <button key={x.label} type="button" className="chip" onClick={() => patch(sKey, { need: x.need, goal: x.goal })}>
                  {x.label}
                </button>
              ))}
            </div>
            {!!presets.data?.length && (
              <>
                <span className="muted small">Or use a ready-made team (no waiting, you can still edit it)</span>
                <div className="examples">
                  {presets.data.map((p) => (
                    <button key={p.id} type="button" className="chip" onClick={() => fromPreset(sKey, p)}>
                      {p.label}
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        )
      )}
    </div>
  );
}

function Thinking({ since }: { since?: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const secs = Math.max(0, Math.round((now - (since ?? now)) / 1000));
  const line = THINKING[Math.min(Math.floor(secs / 9), THINKING.length - 1)];
  return (
    <span className="progress-line" aria-live="polite">
      <Spinner /> {line}… <span className="muted">{`${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`}</span>
    </span>
  );
}

// ---------- 2. the architect's questions ----------

function Questions({ s, sKey, chatId }: { s: Session; sKey: string; chatId?: string }) {
  const qs = s.step?.questions ?? [];
  const answer = (id: string, v: string) => patch(sKey, { answers: { ...s.answers, [id]: v } });
  const answered = qs.filter((q) => s.answers[q.id]?.trim()).length;
  return (
    <div className="forge-hero" style={{ gap: 18 }}>
      <div style={{ display: "grid", gap: 10 }}>
        <span className="pill ember" style={{ justifySelf: "start" }}>
          <MessageSquareText /> Before I design it
        </span>
        <h1 style={{ maxWidth: "22ch", fontSize: "clamp(26px, 4vw, 36px)" }}>{qs.length === 1 ? "One thing would change the layout" : `${qs.length} things would change the layout`}</h1>
        {s.step?.note && <p className="lead-text">{s.step.note}</p>}
      </div>
      {qs.map((q) => (
        <QuestionCard key={q.id} q={q} value={s.answers[q.id] ?? ""} onChange={(v) => answer(q.id, v)} disabled={s.thinking} />
      ))}
      {s.error && <div className="notice error" style={{ justifySelf: "start" }}>{s.error}</div>}
      <div className="row">
        {s.thinking ? (
          <>
            <Thinking since={s.since} />
            <span className="grow" />
            <button className="btn" onClick={() => cancel(sKey)}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <button className="btn ghost" onClick={() => void ask(sKey, { chatId, said: { answers: {} }, designNow: true })}>
              Skip, use your judgement
            </button>
            <span className="grow" />
            <button className="btn primary lg" disabled={!answered} onClick={() => void ask(sKey, { chatId, said: { answers: s.answers } })}>
              <Wand2 /> Design it
            </button>
          </>
        )}
      </div>
    </div>
  );
}

function QuestionCard({ q, value, onChange, disabled }: { q: ArchitectQuestion; value: string; onChange: (v: string) => void; disabled: boolean }) {
  const own = !!value && !q.options.includes(value);
  return (
    <div className="card stack question">
      <div style={{ display: "grid", gap: 4 }}>
        <b style={{ fontSize: 16.5 }}>{q.question}</b>
        {q.why && <span className="muted small">It decides: {q.why}</span>}
      </div>
      <div className="examples">
        {q.options.map((o) => (
          <button key={o} type="button" className={`chip${value === o ? " on" : ""}`} aria-pressed={value === o} disabled={disabled} onClick={() => onChange(value === o ? "" : o)}>
            {o}
          </button>
        ))}
      </div>
      <input className="input" value={own ? value : ""} onChange={(e) => onChange(e.target.value)} placeholder="Or say it your way" disabled={disabled} maxLength={600} aria-label={`Your own answer to: ${q.question}`} />
    </div>
  );
}

// ---------- 3. the design, layout first ----------

function DesignView({ s, d, sKey, bots, chatId }: { s: Session; d: Draft; sKey: string; bots: Bot[]; chatId?: string }) {
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [charterEdit, setCharterEdit] = useState(false);
  const setD = (p: Partial<Draft>) => patch(sKey, { design: { ...d, ...p } });
  const setMembers = (members: DraftMember[]) => setD({ members });
  const update = (key: string, p: Partial<DraftMember>) => setMembers(d.members.map((m) => (m.key === key ? { ...m, ...p } : m)));
  const makeLead = (key: string) => setMembers(d.members.map((m) => ({ ...m, lead: m.key === key })));
  const remove = (key: string) => {
    const left = d.members.filter((m) => m.key !== key);
    if (left.length && !left.some((m) => m.lead)) left[0] = { ...left[0], lead: true };
    setMembers(left);
    if (editing === key) setEditing(null);
  };
  const blank = { owns: "", why: "Added by you." };
  const addExisting = (b: Bot) => {
    setMembers([...d.members, { key: b.id, existingId: b.id, name: b.name, emoji: b.emoji ?? "🤖", role: b.role, instructions: b.instructions ?? "", mode: b.mode ?? "build", webSearch: !!b.webSearch, machine: b.machine ?? "askRisky", lead: !d.members.length, ...blank }]);
    setAdding(false);
  };
  const addBlank = () => {
    const key = newId("draft");
    setMembers([...d.members, { key, existingId: null, name: "", emoji: "🤖", role: "", instructions: "", mode: "build", webSearch: true, machine: "askRisky", lead: !d.members.length, ...blank }]);
    setAdding(false);
    setEditing(key);
  };
  const available = bots.filter((b) => !d.members.some((m) => m.existingId === b.id));
  const editingMember = d.members.find((m) => m.key === editing);
  const L = d.layout;
  const who = (name: string) => d.members.find((m) => m.name.toLowerCase() === name.trim().toLowerCase());
  const extras = !!d.metric || L.schedules.length > 0 || L.heartbeat !== "off";
  const toggleSchedule = (i: number) => patch(sKey, { enable: { ...s.enable, schedules: s.enable.schedules.includes(i) ? s.enable.schedules.filter((x) => x !== i) : [...s.enable.schedules, i] } });

  return (
    <>
      <div className="roster-head">
        <input className="title-edit" value={d.title} onChange={(e) => setD({ title: e.target.value })} aria-label="Team name" maxLength={60} />
        <p className="lead-text">{d.summary}</p>
        <label className="goal-line">
          <Target />
          <textarea rows={Math.max(1, Math.ceil(d.goal.length / 72))} value={d.goal} onChange={(e) => setD({ goal: e.target.value })} aria-label="Team goal" placeholder="Team goal (every bot sees it)" maxLength={1000} />
        </label>
      </div>

      {s.step?.note && (
        <div className="architect-note">
          <Sparkles />
          <span>{s.step.note}</span>
        </div>
      )}

      {/* the layout comes before the bots */}
      <section className="layout-card" aria-label="Team layout">
        <header>
          <div style={{ display: "grid", gap: 6 }}>
            <span className="eyebrow">The layout</span>
            <h2>{L.shapeName}</h2>
          </div>
          <span className={`pill ${L.cost === "light" ? "ok" : L.cost === "heavy" ? "warn" : ""}`} title={L.costWhy}>
            {COST[L.cost]}
          </span>
        </header>
        <p className="why">{L.why}</p>
        {L.costWhy && <p className="muted small" style={{ margin: 0 }}>Cost: {L.costWhy}</p>}

        {!!L.flow.length && (
          <Block icon={<ArrowRight />} title="How one piece of work moves">
            <ol className="flow">
              {L.flow.map((f, i) => {
                const m = who(f.who);
                return (
                  <li key={i}>
                    <span className="n">{i + 1}</span>
                    <span className="body">
                      <span className="who">
                        {m ? <Avatar bot={{ id: m.existingId ?? m.key, emoji: m.emoji }} size="xs" /> : null} {f.who || "The team"}
                      </span>
                      <span>{f.does}</span>
                      {f.then && <span className="then">→ {f.then}</span>}
                    </span>
                  </li>
                );
              })}
            </ol>
          </Block>
        )}

        <div className="layout-grid">
          <Block icon={<ShieldCheck />} title="Where it's checked">
            {L.checks.length ? (
              <ul className="facts">
                {L.checks.map((c, i) => (
                  <li key={i}>
                    <b>{c.what}</b>
                    <span className="muted">
                      {c.by ? `by ${c.by}` : ""}
                      {c.by && c.when ? ", " : ""}
                      {c.when}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">No separate checker: nothing here is costly enough to get wrong to pay for a second pass.</p>
            )}
          </Block>
          <Block icon={<FileText />} title="What the team writes down">
            {L.state.length ? (
              <ul className="facts">
                {L.state.map((f) => (
                  <li key={f.path}>
                    <b className="mono">{f.path}</b>
                    <span className="muted">{f.purpose}</span>
                    {f.owner && <span className="kept">Kept by {f.owner}</span>}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">Nothing beyond the working agreement.</p>
            )}
          </Block>
          {!!L.risks.length && (
            <Block icon={<AlertTriangle />} title="What could go wrong">
              <ul className="facts">
                {L.risks.map((r, i) => (
                  <li key={i}>
                    <b>{r.risk}</b>
                    <span className="muted">{r.guard}</span>
                  </li>
                ))}
              </ul>
            </Block>
          )}
          {!!L.alternatives.length && (
            <Block icon={<Shuffle />} title="Other layouts I weighed">
              <ul className="facts">
                {L.alternatives.map((a, i) => (
                  <li key={i}>
                    <b>{a.option}</b>
                    <span className="muted">{a.tradeoff}</span>
                    <button className="btn sm" style={{ justifySelf: "start", marginTop: 4 }} disabled={s.thinking} onClick={() => void ask(sKey, { chatId, said: { message: `Use this layout instead: ${a.option}` } })}>
                      <Shuffle /> Try this instead
                    </button>
                  </li>
                ))}
              </ul>
            </Block>
          )}
        </div>
      </section>

      <div className="section-title">
        <h2>
          <UserPlus /> Who's on it
        </h2>
      </div>
      <div className="lineup">
        {d.members.map((m) => (
          <div
            key={m.key}
            className={`member${m.lead ? " lead" : ""}${editing === m.key ? " editing" : ""}`}
            style={hueStyle(m)}
            role="button"
            tabIndex={0}
            aria-label={`${m.name || "New bot"}: edit`}
            onClick={() => setEditing(editing === m.key ? null : m.key)}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), setEditing(editing === m.key ? null : m.key))}
          >
            <button
              className="icon sm x"
              aria-label={`Remove ${m.name || "this bot"}`}
              onClick={(e) => {
                e.stopPropagation();
                remove(m.key);
              }}
            >
              <X />
            </button>
            <div className="top">
              <Avatar bot={{ id: m.existingId ?? m.key, emoji: m.emoji }} size="lg" />
              <div style={{ display: "grid", gap: 4 }}>
                <span className="nm who-name">{m.name || "Unnamed bot"}</span>
                <span className="tags">
                  {m.lead && (
                    <span className="pill ember">
                      <Crown /> Lead
                    </span>
                  )}
                  <span className={`pill${m.existingId ? "" : " ok"}`}>{m.existingId ? "Yours" : "New"}</span>
                  {!!m.changes?.length && <span className="pill warn">Changed</span>}
                </span>
              </div>
            </div>
            <div className="rl">{m.role || <span className="muted">Add a role</span>}</div>
            {m.owns && (
              <div className="owns">
                <b>Holds</b> {m.owns}
              </div>
            )}
            {m.why && <div className="why">{m.why}</div>}
          </div>
        ))}
        {d.members.length < MAX && (
          <div style={{ position: "relative" }}>
            <button className="member add" style={{ width: "100%", height: "100%" }} onClick={() => setAdding(!adding)} aria-expanded={adding}>
              <UserPlus style={{ width: 22, height: 22 }} />
              <span>Add a bot</span>
            </button>
            {adding && (
              <div className="menu" style={{ left: 0, right: "auto", top: "calc(100% + 6px)", width: "100%" }}>
                <button onClick={addBlank}>
                  <Plus /> A new bot
                </button>
                {!!available.length && <div className="sep" />}
                {available.map((b) => (
                  <button key={b.id} onClick={() => addExisting(b)}>
                    <Avatar bot={b} size="xs" /> <span className="grow" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{b.name}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
      {editingMember && <MemberEditor key={editingMember.key} m={editingMember} solo={d.members.length === 1} onChange={(p) => update(editingMember.key, p)} onLead={() => makeLead(editingMember.key)} onRemove={() => remove(editingMember.key)} onClose={() => setEditing(null)} />}
      {!d.members.length && <p className="muted">The team is empty. Add a bot, or ask for a change below.</p>}

      <section className="card stack">
        <div className="row">
          <h2 className="grow" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ScrollText style={{ width: 18, height: 18, color: "var(--muted)" }} /> The working agreement
          </h2>
          <button className="btn sm" onClick={() => setCharterEdit(!charterEdit)}>
            {charterEdit ? <><CheckCircle2 /> Done</> : <><Pencil /> Edit</>}
          </button>
        </div>
        <p className="muted small" style={{ margin: 0 }}>
          Every bot on the team reads this at the start of every reply. It is saved as <span className="mono">charter.md</span> in the team's shared memory, where you and the team can change it later.
        </p>
        {charterEdit ? <textarea className="input" rows={12} value={d.charter} onChange={(e) => setD({ charter: e.target.value })} maxLength={3000} aria-label="Working agreement" /> : d.charter.trim() ? <article className="doc memory-doc"><Markdown text={d.charter} /></article> : <p className="muted small">None. Click Edit to write one.</p>}
      </section>

      {extras && (
        <section className="card stack">
          <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <CalendarClock style={{ width: 18, height: 18, color: "var(--muted)" }} /> Runs without you
          </h2>
          <p className="muted small" style={{ margin: 0 }}>
            The architect suggests these. Each one spends from your model budget every time it runs, so they stay off until you tick them. You can add or remove them later in the team's Goals and Automations.
          </p>
          {d.metric && (
            <label className="extra">
              <input type="checkbox" checked={s.enable.metric} onChange={(e) => patch(sKey, { enable: { ...s.enable, metric: e.target.checked } })} />
              <Target />
              <span className="main-col">
                <b>Track a goal: {d.metric.name}</b>
                <span className="muted small">
                  {d.metric.target != null ? `Target: ${d.metric.direction === "lower" ? "at most" : "at least"} ${d.metric.target} ${d.metric.unit}. ` : ""}The team reports the number with evidence and reviews it weekly.
                </span>
              </span>
            </label>
          )}
          {L.schedules.map((sc, i) => (
            <label key={i} className="extra">
              <input type="checkbox" checked={s.enable.schedules.includes(i)} onChange={() => toggleSchedule(i)} />
              <CalendarClock />
              <span className="main-col">
                <b>
                  {sc.title} <span className="muted" style={{ fontWeight: 450 }}>· {cronInWords(sc.cron)}</span>
                </b>
                <span className="muted small">{sc.task}</span>
              </span>
            </label>
          ))}
          {L.heartbeat !== "off" && (
            <label className="extra">
              <input type="checkbox" checked={s.enable.heartbeat} onChange={(e) => patch(sKey, { enable: { ...s.enable, heartbeat: e.target.checked } })} />
              <HeartPulse />
              <span className="main-col">
                <b>Check in {BEAT[L.heartbeat]}</b>
                <span className="muted small">{L.heartbeatWhy || "The Lead looks at its checklist and acts only if something needs doing."}</span>
              </span>
            </label>
          )}
        </section>
      )}

      <div className="card tint" style={{ display: "grid", gap: 10 }}>
        <label className="check" style={{ fontWeight: 550 }}>
          <input type="checkbox" checked={s.kickoff} onChange={(e) => patch(sKey, { kickoff: e.target.checked })} /> Send a first message to get them started
        </label>
        {s.kickoff && <textarea className="input" rows={3} value={d.kickoff} onChange={(e) => setD({ kickoff: e.target.value })} aria-label="First message" />}
      </div>
    </>
  );
}

function Block({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <div className="layout-block">
      <h3>
        {icon} {title}
      </h3>
      {children}
    </div>
  );
}

// ---------- 4. asking for a change ----------

function Revise({ s, sKey, chatId }: { s: Session; sKey: string; chatId?: string }) {
  const [text, setText] = useState("");
  const reviseRef = useRef<HTMLTextAreaElement>(null);
  const reviseDrop = useTextDrop(reviseRef, text, setText, { disabled: s.thinking, maxLength: 3000 });
  const send = (message: string) => {
    if (!message.trim() || s.thinking) return;
    setText("");
    void ask(sKey, { chatId, said: { message: message.trim() } });
  };
  return (
    <section className="revise" aria-label="Change the design">
      <h2>
        <RotateCcw /> Not quite right?
      </h2>
      <p className="muted small" style={{ margin: 0 }}>
        Say what to change in your own words. The architect keeps what you've edited, changes what has to change with it, and tells you what it traded.
      </p>
      {s.thinking ? (
        <div className="row">
          <Thinking since={s.since} />
          <span className="grow" />
          <button className="btn" onClick={() => cancel(sKey)}>
            Cancel
          </button>
        </div>
      ) : (
        <>
          <div className="examples">
            {NUDGES.map((n) => (
              <button key={n} type="button" className="chip" onClick={() => send(n)}>
                {n}
              </button>
            ))}
          </div>
          <form
            className={`row drop-zone${reviseDrop.active ? " drop-on" : ""}`}
            {...reviseDrop.props}
            style={{ alignItems: "flex-end", flexWrap: "nowrap" }}
            onSubmit={(e) => {
              e.preventDefault();
              send(text);
            }}
          >
            <DropHint active={reviseDrop.active} label="Drop text, a link or a text file" />
            <textarea ref={reviseRef} className="input grow" rows={2} style={{ minHeight: 0 }} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. I don't need a separate writer; have the researcher write it up. And check prices against two sources." maxLength={3000} aria-label="What to change" />
            <button className="btn primary" disabled={!text.trim()}>
              <Wand2 /> Revise
            </button>
          </form>
        </>
      )}
    </section>
  );
}

function MemberEditor({ m, solo, onChange, onLead, onRemove, onClose }: { m: DraftMember; solo: boolean; onChange: (p: Partial<DraftMember>) => void; onLead: () => void; onRemove: () => void; onClose: () => void }) {
  const retuned = !!m.existingId && !!m.changes?.length;
  return (
    <section className="edit-panel" aria-label={`Edit ${m.name || "new bot"}`}>
      <div className="row">
        <Avatar bot={{ id: m.existingId ?? m.key, emoji: m.emoji }} size="sm" />
        <h2 className="grow">{m.existingId ? m.name : m.name || "New bot"}</h2>
        {!solo && !m.lead && (
          <button className="btn sm" onClick={onLead}>
            <Crown /> Make lead
          </button>
        )}
        <button className="btn sm ghost danger" onClick={onRemove}>
          <Trash2 /> Remove
        </button>
        <button className="icon sm" onClick={onClose} aria-label="Close">
          <X />
        </button>
      </div>
      {m.existingId && !retuned ? (
        <p className="muted small" style={{ margin: 0 }}>
          This is one of your bots, so it joins as it is, with its memory and skills. To change how it works, <Link href={`/bots/${m.existingId}`}>edit it in Bots</Link>.
        </p>
      ) : m.existingId ? (
        <>
          <p className="muted small" style={{ margin: 0 }}>
            This is one of your bots. The architect would change its {m.changes!.map((c) => CHANGE[c] ?? c).join(", ")}; it keeps its memory and skills.
          </p>
          {m.changes!.includes("instructions") && (
            <Field label="New instructions">
              <textarea className="input" rows={6} value={m.instructions} onChange={(e) => onChange({ instructions: e.target.value })} />
            </Field>
          )}
          <div className="row">
            <button className="btn sm" onClick={() => onChange({ changes: undefined })}>
              <RotateCcw /> Keep it as it is
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="two">
            <Field label="Emoji">
              <input className="input" style={{ textAlign: "center", fontSize: 20 }} value={m.emoji} onChange={(e) => onChange({ emoji: e.target.value.slice(0, 8) })} />
            </Field>
            <Field label="Name">
              <input className="input" value={m.name} onChange={(e) => onChange({ name: e.target.value })} maxLength={40} autoFocus={!m.name} />
            </Field>
          </div>
          <Field label="Role">
            <input className="input" value={m.role} onChange={(e) => onChange({ role: e.target.value })} placeholder="One line: what this bot does" maxLength={200} />
          </Field>
          <Field label="How it works" hint="Its personality and instructions, in the second person.">
            <textarea className="input" rows={6} value={m.instructions} onChange={(e) => onChange({ instructions: e.target.value })} />
          </Field>
          <div className="row" style={{ gap: 18, alignItems: "flex-end" }}>
            <Field label="Thinking">
              <Seg<Mode> value={m.mode} onChange={(mode) => onChange({ mode })} options={[{ value: "fast", label: "Fast" }, { value: "build", label: "Build" }, { value: "deep", label: "Deep" }]} />
            </Field>
            <Field label="Team machine">
              <select className="input" value={m.machine} onChange={(e) => onChange({ machine: e.target.value as MachinePolicy })}>
                <option value="askRisky">Ask before risky commands</option>
                <option value="askAlways">Ask before every command</option>
                <option value="free">Run freely</option>
                <option value="off">No machine access</option>
              </select>
            </Field>
            <label className="check" style={{ height: 40 }}>
              <input type="checkbox" className="switch" checked={m.webSearch} onChange={(e) => onChange({ webSearch: e.target.checked })} /> Web search
            </label>
          </div>
        </>
      )}
    </section>
  );
}
