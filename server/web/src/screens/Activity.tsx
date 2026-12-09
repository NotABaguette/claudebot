import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { enc, get, post } from "../api.ts";
import { botMap, qc, useBots, useChats, usePendingApprovals } from "../queries.ts";
import type { Approval, Run, RunItem } from "../types.ts";
import { Act, Field, Loading, Modal, Page, Seg, StatusPill, ago, toast, usd } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";

export function Activity() {
  const [tab, setTab] = useState<"approvals" | "runs">("approvals");
  const approvals = usePendingApprovals();
  return (
    <Page title="Activity" actions={<Seg value={tab} onChange={setTab} options={[{ value: "approvals", label: `Approvals${approvals.data?.length ? ` (${approvals.data.length})` : ""}` }, { value: "runs", label: "Runs" }]} />}>
      {tab === "approvals" ? <Approvals /> : <RunRows />}
    </Page>
  );
}

function Approvals() {
  const q = usePendingApprovals();
  const chats = useChats();
  const title = (id: string) => chats.data?.find((c) => c.id === id)?.title ?? id;
  const decide = async (a: Approval, allow: boolean) => {
    await post(`/approvals/${enc(a.id)}`, { allow });
    await qc.invalidateQueries({ queryKey: ["approvals"] });
  };
  if (q.isLoading || q.error) return <Loading error={q.error} />;
  if (!q.data?.length) return <div className="empty">Nothing waiting for you. ✨</div>;
  return (
    <div className="stack">
      {q.data.map((a) => (
        <div key={a.id} className="approval">
          <div className="row small">
            <b className="grow">{title(a.chat_id)}</b>
            <span className="muted">{ago(a.created_at)}</span>
          </div>
          <div className="small muted">
            {a.tool === "bash" ? "Run a command" : a.tool}
            {a.reason ? ` — ${a.reason}` : ""}
          </div>
          <pre>{a.command}</pre>
          <div className="row">
            <Act className="btn small primary" onClick={() => decide(a, true)}>
              Allow
            </Act>
            <Act className="btn small danger" onClick={() => decide(a, false)}>
              Deny
            </Act>
            {a.run_id && <Link href={`/runs/${a.run_id}`}>open run</Link>}
          </div>
        </div>
      ))}
    </div>
  );
}

export function RunRows({ chatId }: { chatId?: string }) {
  const q = useQuery({ queryKey: ["runs", chatId ?? "all"], queryFn: () => get<Run[]>(`/runs${chatId ? `?chat=${enc(chatId)}` : ""}`), refetchInterval: 10_000 });
  const chats = useChats();
  if (q.isLoading || q.error) return <Loading error={q.error} />;
  if (!q.data?.length) return <div className="empty">No background runs yet.</div>;
  return (
    <div className="list">
      {q.data.map((r) => (
        <Link key={r.id} href={`/runs/${r.id}`} className="item">
          <span className="emoji">{r.kind === "loop" ? "🔁" : "☁️"}</span>
          <span className="grow">
            <b>{r.title || r.id}</b>
            <div className="sub">
              {!chatId && `${chats.data?.find((c) => c.id === r.chat_id)?.title ?? ""} · `}
              {ago(r.created_at)} · {usd(r.cost_usd)}
            </div>
          </span>
          <StatusPill status={r.status} />
        </Link>
      ))}
    </div>
  );
}

export function ChatRuns({ id }: { id: string }) {
  const [start, setStart] = useState<"run" | "loop" | null>(null);
  return (
    <Page
      title="Background runs"
      back={`/chats/${id}`}
      actions={
        <div className="row">
          <button className="btn small" onClick={() => setStart("loop")}>
            🔁 Loop
          </button>
          <button className="btn small primary" onClick={() => setStart("run")}>
            + Run
          </button>
        </div>
      }
    >
      <RunRows chatId={id} />
      {start && <StartRun chatId={id} loop={start === "loop"} onClose={() => setStart(null)} />}
    </Page>
  );
}

function StartRun({ chatId, loop, onClose }: { chatId: string; loop: boolean; onClose: () => void }) {
  const [, nav] = useLocation();
  const [prompt, setPrompt] = useState("");
  const [budget, setBudget] = useState(loop ? "5" : "2");
  const [maxLoops, setMaxLoops] = useState("5");
  return (
    <Modal title={loop ? "Loop until done" : "Start a background run"} onClose={onClose}>
      <div className="stack">
        <p className="muted small" style={{ margin: 0 }}>
          {loop ? "A Master plans, the team works in loops and checks the result against your goal each time." : "The team works on the machine in the background; the result comes back to the chat."}
        </p>
        <Field label={loop ? "Goal" : "Task"}>
          <textarea className="input" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} autoFocus />
        </Field>
        <div className="row">
          <Field label="Budget (USD)">
            <input className="input" type="number" min="0" step="0.5" value={budget} onChange={(e) => setBudget(e.target.value)} />
          </Field>
          {loop && (
            <Field label="Max loops">
              <input className="input" type="number" min="1" max="20" value={maxLoops} onChange={(e) => setMaxLoops(e.target.value)} />
            </Field>
          )}
        </div>
        <div className="row end">
          <Act
            className="btn primary"
            disabled={!prompt.trim()}
            onClick={async () => {
              const r = loop
                ? await post<{ runId?: string; id?: string }>("/loops", { chatId, goal: prompt.trim(), maxLoops: Number(maxLoops) || 5, budgetUsd: Number(budget) || undefined })
                : await post<{ runId?: string; id?: string }>("/runs", { chatId, prompt: prompt.trim(), budgetUsd: Number(budget) || undefined });
              await qc.invalidateQueries({ queryKey: ["runs"] });
              const rid = r.runId ?? r.id;
              onClose();
              if (rid) nav(`/runs/${rid}`);
            }}
          >
            Start
          </Act>
        </div>
      </div>
    </Modal>
  );
}

export function RunView({ id }: { id: string }) {
  const [items, setItems] = useState<(RunItem & { seq: number })[]>([]);
  const [conn, setConn] = useState(true);
  const run = useQuery({ queryKey: ["run", id], queryFn: async () => (await get<Run[]>(`/runs`)).find((r) => r.id === id) ?? null, refetchInterval: 5000 });
  const loop = useQuery({ queryKey: ["loop", id], queryFn: () => get<{ goal: string; loop: number; maxLoops: number; spentUsd: number; budgetUsd: number; paused: boolean; checklist: { item: string; done: boolean; evidence?: string }[] }>(`/loops/${enc(id)}`), enabled: id.startsWith("loop_"), refetchInterval: 5000 });
  const bots = useBots();
  const map = botMap(bots.data);
  const [reply, setReply] = useState("");
  const [mode, setMode] = useState<"steer" | "queue" | "interrupt">("steer");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const es = new EventSource(`/runs/${enc(id)}/stream`, { withCredentials: true });
    es.onmessage = (m) => {
      const it = JSON.parse(m.data) as RunItem;
      const seq = Number(m.lastEventId) || 0;
      setItems((cur) => (cur.some((c) => c.seq === seq && seq) ? cur : [...cur, { ...it, seq }]));
    };
    es.onopen = () => setConn(true);
    es.onerror = () => setConn(false);
    return () => es.close();
  }, [id]);
  useEffect(() => end.current?.scrollIntoView({ block: "end" }), [items.length]);

  const r = run.data;
  const active = r && ["running", "waiting", "queued"].includes(r.status);
  const nameOf = (b?: string) => (b ? map.get(b)?.name ?? b : "");
  return (
    <Page
      title={r?.title || "Run"}
      back={r ? `/chats/${r.chat_id}/runs` : "/activity"}
      actions={
        <div className="row">
          {r && <StatusPill status={r.status} />}
          {active && (
            <Act className="btn small danger" confirm="Stop this run?" onClick={() => post(`/runs/${enc(id)}/stop`).then(() => run.refetch())}>
              Stop
            </Act>
          )}
        </div>
      }
    >
      <div className="stack">
        {r && (
          <div className="muted small">
            {ago(r.created_at)} · {usd(r.cost_usd)}
            {!conn && " · reconnecting…"}
          </div>
        )}
        {loop.data && (
          <div className="card">
            <b>🎯 {loop.data.goal}</b>
            <div className="muted small">
              Loop {loop.data.loop}/{loop.data.maxLoops} · {usd(loop.data.spentUsd)} of {usd(loop.data.budgetUsd)}
              {loop.data.paused && " · paused"}
            </div>
            {!!loop.data.checklist.length && (
              <ul style={{ margin: "8px 0 0", paddingLeft: 18 }}>
                {loop.data.checklist.map((c, i) => (
                  <li key={i}>
                    {c.done ? "✅" : "⬜️"} {c.item}
                  </li>
                ))}
              </ul>
            )}
            <div className="row" style={{ marginTop: 8 }}>
              {active && !loop.data.paused && (
                <Act className="btn small" onClick={() => post(`/loops/${enc(id)}/pause`).then(() => loop.refetch())}>
                  Pause
                </Act>
              )}
              {(loop.data.paused || r?.status === "limit") && (
                <Act className="btn small" onClick={() => post(`/loops/${enc(id)}/resume`, { extraLoops: 3 }).then(() => loop.refetch())}>
                  Resume (+3 loops)
                </Act>
              )}
            </div>
          </div>
        )}
        {items.map((it) => (
          <RunItemView key={`${it.seq}-${it.id}`} it={it} name={nameOf} runId={id} />
        ))}
        {!items.length && <div className="empty">Waiting for the first step…</div>}
        <div ref={end} />
        {r && !active && (
          <div className="card row">
            <span className="grow">How did it go?</span>
            <Act className={`btn small${r.outcome?.includes('"good"') ? " primary" : ""}`} onClick={() => post(`/runs/${enc(id)}/outcome`, { result: "good" }).then(() => (toast("Thanks"), run.refetch()))}>
              👍 Good result
            </Act>
            <Act className={`btn small${r.outcome?.includes('"bad"') ? " primary" : ""}`} onClick={() => post(`/runs/${enc(id)}/outcome`, { result: "bad" }).then(() => (toast("Thanks — the Coach will look at it"), run.refetch()))}>
              👎 Bad result
            </Act>
          </div>
        )}
        {active && (
          <div className="card stack">
            <textarea className="input" rows={2} value={reply} onChange={(e) => setReply(e.target.value)} placeholder={id.startsWith("loop_") ? "Steer the loop…" : "Tell the team something…"} />
            <div className="row">
              {!id.startsWith("loop_") && <Seg value={mode} onChange={setMode} options={[{ value: "steer", label: "Steer now" }, { value: "queue", label: "After this step" }, { value: "interrupt", label: "Interrupt" }]} />}
              <span className="grow" />
              <Act
                className="btn primary small"
                disabled={!reply.trim()}
                onClick={async () => {
                  await post(`/runs/${enc(id)}/reply`, { text: reply.trim(), mode });
                  setReply("");
                  toast("Sent");
                }}
              >
                Send
              </Act>
            </div>
          </div>
        )}
      </div>
    </Page>
  );
}

function RunItemView({ it, name, runId }: { it: RunItem; name: (b?: string) => string; runId: string }) {
  switch (it.kind) {
    case "message":
      return (
        <div className="msg">
          <div className="avatar">☁️</div>
          <div className="body">
            <div className="who">{name(it.bot) || "Team"}</div>
            <Markdown text={it.text ?? ""} />
          </div>
        </div>
      );
    case "handoff":
      return (
        <div className="handoff">
          {name(it.bot)} → {name(it.to)}
          {it.text ? `: ${it.text.slice(0, 80)}` : ""}
        </div>
      );
    case "activity":
      return <div className="step" style={{ padding: "6px 10px" }}><span className="lbl">{it.text}</span></div>;
    case "approval":
      return (
        <div className="approval">
          <div className="small">⚠️ {it.text}</div>
          {it.toolUseId && (
            <div className="row" style={{ marginTop: 6 }}>
              <Act className="btn small primary" onClick={() => post(`/runs/${enc(runId)}/confirm`, { toolUseId: it.toolUseId, allow: true })}>
                Allow
              </Act>
              <Act className="btn small danger" onClick={() => post(`/runs/${enc(runId)}/confirm`, { toolUseId: it.toolUseId, allow: false })}>
                Deny
              </Act>
            </div>
          )}
        </div>
      );
    case "status":
      return <div className="note">{it.status}{it.text ? ` — ${it.text}` : ""}</div>;
    case "loop":
      return <div className="note">🔁 {it.loop?.phase === "plan" ? "Plan ready" : it.loop?.achieved ? `Goal achieved after loop ${it.loop.n}` : `Loop ${it.loop?.n}/${it.loop?.maxLoops} ${it.loop?.phase ?? ""}`}{it.text ? ` — ${it.text}` : ""}</div>;
    default:
      return null;
  }
}
