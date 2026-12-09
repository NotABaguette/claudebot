import { ArrowLeft, ArrowRight, Crown, Plus, RefreshCw, Sparkles, Target, Trash2, UserPlus, Wand2, X } from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Link, useLocation } from "wouter";
import { api, enc, newId, post } from "../api.ts";
import { qc, useBots } from "../queries.ts";
import type { Bot, MachinePolicy, Mode, Proposal, ProposedMember } from "../types.ts";
import { Avatar, hueOf } from "../ui/Avatar.tsx";
import { Bar, Field, Seg, Spinner, toastError } from "../ui/kit.tsx";

const MAX = 5;

const EXAMPLES = [
  { label: "Launch a newsletter", need: "I want to start a weekly newsletter about indie game development: find stories, write the issues, and keep a consistent voice.", goal: "First three issues drafted and a list of 30 sources" },
  { label: "Fix my web app's bugs", need: "My Next.js app has a backlog of bugs on GitHub. I need someone to reproduce them, fix them with tests, and review each other's changes.", goal: "Close the 10 oldest issues with tested pull requests" },
  { label: "Research a market", need: "I'm thinking of opening a specialty coffee shop. Research the market in my city, competitors, costs and pricing, and challenge my assumptions.", goal: "A go / no-go memo with numbers and sources" },
  { label: "Plan a trip", need: "Plan a two-week trip to Japan in April for two people on a mid budget: route, places to stay, food, and a day-by-day plan.", goal: "A day-by-day itinerary with bookings to make" },
];

const THINKING = ["Reading what you need", "Looking at the bots you already have", "Finding the gaps", "Choosing a lead", "Writing instructions for new teammates", "Lining up the team"];

/** A member being edited in the builder; `key` survives edits and reorders. */
type Draft = ProposedMember & { key: string };

const hueStyle = (m: Draft): CSSProperties => ({ "--hue": hueOf(m.existingId ?? m.key) }) as CSSProperties;

export function Builder() {
  const bots = useBots();
  const [, nav] = useLocation();
  const [need, setNeed] = useState(() => sessionStorage.getItem("builder:need") ?? "");
  const [goal, setGoal] = useState(() => sessionStorage.getItem("builder:goal") ?? "");
  const [stage, setStage] = useState<"ask" | "planning" | "proposal">("ask");
  const [title, setTitle] = useState("");
  const [teamGoal, setTeamGoal] = useState("");
  const [summary, setSummary] = useState("");
  const [kickoff, setKickoff] = useState("");
  const [sendKickoff, setSendKickoff] = useState(true);
  const [members, setMembers] = useState<Draft[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [creating, setCreating] = useState(false);
  const [err, setErr] = useState("");
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    sessionStorage.setItem("builder:need", need);
    sessionStorage.setItem("builder:goal", goal);
  }, [need, goal]);
  useEffect(() => () => abort.current?.abort(), []);

  const plan = async () => {
    if (need.trim().length < 8) return;
    setErr("");
    setStage("planning");
    setEditing(null);
    setAdding(false);
    const ac = new AbortController();
    abort.current = ac;
    try {
      const p = await api<Proposal>("POST", "/builder/plan", { need: need.trim(), goal: goal.trim() || undefined }, { signal: ac.signal });
      setTitle(p.title);
      setTeamGoal(p.goal);
      setSummary(p.summary);
      setKickoff(p.kickoff);
      setMembers(p.members.map((m) => ({ ...m, key: m.existingId ?? newId("draft") })));
      setStage("proposal");
    } catch (e) {
      if (ac.signal.aborted) return;
      setErr((e as Error).message);
      setStage("ask");
    }
  };

  const update = (key: string, p: Partial<Draft>) => setMembers((ms) => ms.map((m) => (m.key === key ? { ...m, ...p } : m)));
  const makeLead = (key: string) => setMembers((ms) => ms.map((m) => ({ ...m, lead: m.key === key })));
  const remove = (key: string) =>
    setMembers((ms) => {
      const left = ms.filter((m) => m.key !== key);
      if (left.length && !left.some((m) => m.lead)) left[0] = { ...left[0], lead: true };
      return left;
    });
  const addExisting = (b: Bot) => {
    setMembers((ms) => [...ms, { key: b.id, existingId: b.id, name: b.name, emoji: b.emoji ?? "🤖", role: b.role, instructions: "", mode: b.mode ?? "build", webSearch: !!b.webSearch, machine: b.machine ?? "askRisky", why: "Added by you.", lead: !ms.length }]);
    setAdding(false);
  };
  const addBlank = () => {
    const key = newId("draft");
    setMembers((ms) => [...ms, { key, existingId: null, name: "", emoji: "🤖", role: "", instructions: "", mode: "build", webSearch: true, machine: "askRisky", why: "Added by you.", lead: !ms.length }]);
    setAdding(false);
    setEditing(key);
  };

  const create = async () => {
    setErr("");
    const blank = members.find((m) => !m.existingId && (!m.name.trim() || !m.role.trim()));
    if (blank) {
      setEditing(blank.key);
      setErr("Every new bot needs a name and a role.");
      return;
    }
    setCreating(true);
    try {
      const r = await post<{ chatId: string; created: string[] }>("/builder/apply", { title, goal: teamGoal, members });
      await Promise.all([qc.invalidateQueries({ queryKey: ["bots"] }), qc.invalidateQueries({ queryKey: ["chats"] })]);
      if (sendKickoff && kickoff.trim()) {
        await post(`/chats/${enc(r.chatId)}/messages`, { clientId: newId("kick").replace("_", "-"), text: kickoff.trim(), attachments: [] }).catch(toastError);
      }
      sessionStorage.removeItem("builder:need");
      sessionStorage.removeItem("builder:goal");
      nav(`/chats/${r.chatId}`);
    } catch (e) {
      setErr((e as Error).message);
      setCreating(false);
    }
  };

  const available = (bots.data ?? []).filter((b) => !members.some((m) => m.existingId === b.id));
  const editingMember = members.find((m) => m.key === editing);
  const reused = members.filter((m) => m.existingId).length;

  return (
    <>
      <Bar title="Build a team" back="/" sub={stage === "proposal" ? `${members.length} bot${members.length === 1 ? "" : "s"} · ${reused} reused, ${members.length - reused} new` : undefined}>
        {stage === "proposal" && (
          <button className="btn ghost sm" onClick={() => setStage("ask")}>
            <ArrowLeft /> Change the brief
          </button>
        )}
      </Bar>
      <div className="page forge">
        {stage !== "proposal" ? (
          <div className="forge-hero">
            <div style={{ display: "grid", gap: 12 }}>
              <h1>What should your team get done?</h1>
              <p className="lead-text">Describe the work in your own words. Forge picks bots you already have where they fit, drafts new ones for the gaps, and puts them in one chat with a lead.</p>
            </div>
            <form
              className="ask"
              onSubmit={(e) => {
                e.preventDefault();
                void plan();
              }}
            >
              <textarea
                value={need}
                onChange={(e) => setNeed(e.target.value)}
                placeholder="e.g. I sell handmade ceramics online. I need help writing product pages, answering customer emails and planning a holiday sale."
                aria-label="What you need"
                disabled={stage === "planning"}
                maxLength={4000}
                autoFocus
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault();
                    void plan();
                  }
                }}
              />
              <div className="goal">
                <Target />
                <input value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Goal, if you have one: how you'll know it worked" aria-label="Goal" disabled={stage === "planning"} maxLength={2000} />
              </div>
              <div className="foot">
                <span className="muted">
                  {stage === "planning" ? (
                    <Thinking />
                  ) : (
                    <span className="quiet row" style={{ gap: 8 }}>
                      <Sparkles style={{ width: 15, height: 15 }} /> Nothing is created until you say so.
                    </span>
                  )}
                </span>
                {stage === "planning" ? (
                  <button type="button" className="btn" onClick={() => (abort.current?.abort(), setStage("ask"))}>
                    Cancel
                  </button>
                ) : (
                  <button className="btn primary lg" disabled={need.trim().length < 8}>
                    <Wand2 /> Design my team
                  </button>
                )}
              </div>
            </form>
            {err && <div className="notice error" style={{ justifySelf: "start" }}>{err}</div>}
            {stage === "planning" ? (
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
            ) : (
              <div style={{ display: "grid", gap: 10 }}>
                <span className="muted small">Or start from an example</span>
                <div className="examples">
                  {EXAMPLES.map((x) => (
                    <button key={x.label} type="button" className="chip" onClick={() => (setNeed(x.need), setGoal(x.goal))}>
                      {x.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="page-in wide" style={{ paddingBottom: 0 }}>
            <div className="roster-head">
              <input className="title-edit" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Team name" maxLength={60} />
              <p className="lead-text">{summary}</p>
              <label className="goal-line">
                <Target />
                <textarea rows={Math.max(1, Math.ceil(teamGoal.length / 72))} value={teamGoal} onChange={(e) => setTeamGoal(e.target.value)} aria-label="Team goal" placeholder="Team goal (every bot sees it)" maxLength={1000} />
              </label>
            </div>

            <div className="lineup">
              {members.map((m) => (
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
                      if (editing === m.key) setEditing(null);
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
                      </span>
                    </div>
                  </div>
                  <div className="rl">{m.role || <span className="muted">Add a role</span>}</div>
                  {m.why && <div className="why">{m.why}</div>}
                </div>
              ))}
              {members.length < MAX && (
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

            {editingMember && <MemberEditor key={editingMember.key} m={editingMember} solo={members.length === 1} onChange={(p) => update(editingMember.key, p)} onLead={() => makeLead(editingMember.key)} onRemove={() => (remove(editingMember.key), setEditing(null))} onClose={() => setEditing(null)} />}

            {!members.length && <p className="muted">The team is empty. Add a bot, or change the brief and design it again.</p>}

            <div className="card tint" style={{ display: "grid", gap: 10 }}>
              <label className="check" style={{ fontWeight: 550 }}>
                <input type="checkbox" checked={sendKickoff} onChange={(e) => setSendKickoff(e.target.checked)} /> Send a first message to get them started
              </label>
              {sendKickoff && <textarea className="input" rows={3} value={kickoff} onChange={(e) => setKickoff(e.target.value)} aria-label="First message" />}
            </div>

            <div className="build-bar">
              {err && <div className="notice error">{err}</div>}
              <button className="btn" onClick={plan} disabled={creating}>
                <RefreshCw /> Try another team
              </button>
              <span className="grow" />
              <button className="btn primary lg" onClick={create} disabled={!members.length || creating}>
                {creating ? <Spinner /> : <>Create team <ArrowRight /></>}
              </button>
            </div>
          </div>
        )}
      </div>
    </>
  );
}

function Thinking() {
  const [i, setI] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setI((n) => Math.min(n + 1, THINKING.length - 1)), 2200);
    return () => clearInterval(t);
  }, []);
  return (
    <span className="progress-line" aria-live="polite">
      <Spinner /> {THINKING[i]}…
    </span>
  );
}

function MemberEditor({ m, solo, onChange, onLead, onRemove, onClose }: { m: Draft; solo: boolean; onChange: (p: Partial<Draft>) => void; onLead: () => void; onRemove: () => void; onClose: () => void }) {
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
      {m.existingId ? (
        <p className="muted small" style={{ margin: 0 }}>
          This is one of your bots, so it joins as it is, with its memory and skills. To change how it works, <Link href={`/bots/${m.existingId}`}>edit it in Bots</Link>.
        </p>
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
            <textarea className="input" rows={5} value={m.instructions} onChange={(e) => onChange({ instructions: e.target.value })} />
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
