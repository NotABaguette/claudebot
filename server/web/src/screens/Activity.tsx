import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Circle, Cloud, Inbox, Play, Repeat, ShieldAlert, ThumbsDown, ThumbsUp, Target } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { enc, get, post } from "../api.ts";
import { botMap, qc, useBots, useChats, usePendingApprovals } from "../queries.ts";
import type { Approval, Run, RunItem } from "../types.ts";
import { Avatar, nameStyle } from "../ui/Avatar.tsx";
import { Act, Empty, Field, Loading, Modal, Page, Seg, Spinner, StatusPill, ago, toast, usd } from "../ui/kit.tsx";
import { DropTextarea } from "../ui/drop.tsx";
import { Markdown } from "../ui/Markdown.tsx";

export function Activity() {
  const [tab, setTab] = useState<"approvals" | "runs">("approvals");
  const approvals = usePendingApprovals();
  return (
    <Page
      title="Activity"
      heading={
        <div className="page-head">
          <h1>Activity</h1>
          <Seg value={tab} onChange={setTab} options={[{ value: "approvals", label: `Waiting for you${approvals.data?.length ? ` · ${approvals.data.length}` : ""}` }, { value: "runs", label: "Background runs" }]} />
        </div>
      }
    >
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
  if (!q.data?.length) return <Empty icon={<Inbox />} title="All clear">When a bot needs your OK to run something, it shows up here.</Empty>;
  return (
    <div className="stack">
      {q.data.map((a) => (
        <div key={a.id} className="approval">
          <div className="q">
            <ShieldAlert /> <span className="grow">{title(a.chat_id)}</span>
            <span className="muted small" style={{ fontWeight: 450 }}>{ago(a.created_at)}</span>
          </div>
          <div className="small muted">
            {a.tool === "bash" ? "Wants to run a command" : `Wants to use ${a.tool}`}
            {a.reason ? `: ${a.reason}` : ""}
          </div>
          <pre>{a.command}</pre>
          <div className="row">
            <Act className="btn sm dark" onClick={() => decide(a, true)}>
              Allow
            </Act>
            <Act className="btn sm" onClick={() => decide(a, false)}>
              Deny
            </Act>
            <span className="grow" />
            {a.run_id && <Link href={`/runs/${a.run_id}`} className="small">Open run</Link>}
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
  if (!q.data?.length) return <Empty icon={<Cloud />} title="No background runs yet">Ask a bot to work on something in the background, or start a run from a chat.</Empty>;
  return (
    <div className="list">
      {q.data.map((r) => (
        <Link key={r.id} href={`/runs/${r.id}`} className="item">
          <span className="ava sm" style={{ background: "var(--hover)", boxShadow: "none" }}>{r.kind === "loop" ? <Repeat style={{ width: 15, height: 15 }} /> : <Cloud style={{ width: 15, height: 15 }} />}</span>
          <span className="main-col">
            <span className="t">{r.title || r.id}</span>
            <span className="s">
              {!chatId && `${chats.data?.find((c) => c.id === r.chat_id)?.title ?? ""} · `}
              {ago(r.created_at)} · {usd(r.cost_usd)}
            </span>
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
        <>
          <button className="btn sm" onClick={() => setStart("loop")}>
            <Repeat /> Loop until done
          </button>
          <button className="btn sm primary" onClick={() => setStart("run")}>
            <Play /> Start a run
          </button>
        </>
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
          <DropTextarea className="input" rows={5} value={prompt} onChange={setPrompt} autoFocus aria-label={loop ? "Goal" : "Task"} />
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
        <>
          {r && <StatusPill status={r.status} />}
          {active && (
            <Act className="btn sm danger" confirm="Stop this run?" onClick={() => post(`/runs/${enc(id)}/stop`).then(() => run.refetch())}>
              Stop
            </Act>
          )}
        </>
      }
    >
      <div className="stack">
        {r && (
          <div className="muted small">
            {ago(r.created_at)} · {usd(r.cost_usd)}
            {!conn && " · reconnecting"}
          </div>
        )}
        {loop.data && (
          <div className="card">
            <b className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}><Target style={{ width: 18, height: 18, color: "var(--ember)", marginTop: 3 }} /> {loop.data.goal}</b>
            <div className="muted small">
              Loop {loop.data.loop}/{loop.data.maxLoops} · {usd(loop.data.spentUsd)} of {usd(loop.data.budgetUsd)}
              {loop.data.paused && " · paused"}
            </div>
            {!!loop.data.checklist.length && (
              <div style={{ display: "grid", gap: 6, marginTop: 10 }}>
                {loop.data.checklist.map((c, i) => (
                  <div key={i} className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }} title={c.evidence}>
                    {c.done ? <CheckCircle2 style={{ width: 17, height: 17, color: "var(--ok)", marginTop: 2 }} /> : <Circle style={{ width: 17, height: 17, color: "var(--muted)", marginTop: 2 }} />} <span>{c.item}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="row" style={{ marginTop: 8 }}>
              {active && !loop.data.paused && (
                <Act className="btn sm" onClick={() => post(`/loops/${enc(id)}/pause`).then(() => loop.refetch())}>
                  Pause
                </Act>
              )}
              {(loop.data.paused || r?.status === "limit") && (
                <Act className="btn sm" onClick={() => post(`/loops/${enc(id)}/resume`, { extraLoops: 3 }).then(() => loop.refetch())}>
                  Resume (+3 loops)
                </Act>
              )}
            </div>
          </div>
        )}
        {items.map((it) => (
          <RunItemView key={`${it.seq}-${it.id}`} it={it} name={nameOf} runId={id} botEmoji={(b) => map.get(b)?.emoji} />
        ))}
        {!items.length && <div className="empty"><Spinner /> Waiting for the first step</div>}
        <div ref={end} />
        {r && !active && (
          <div className="card row">
            <span className="grow">How did it go?</span>
            <Act className={`btn sm${r.outcome?.includes('"good"') ? " primary" : ""}`} onClick={() => post(`/runs/${enc(id)}/outcome`, { result: "good" }).then(() => (toast("Thanks"), run.refetch()))}>
              <ThumbsUp /> Good result
            </Act>
            <Act className={`btn sm${r.outcome?.includes('"bad"') ? " primary" : ""}`} onClick={() => post(`/runs/${enc(id)}/outcome`, { result: "bad" }).then(() => (toast("Thanks. The Coach will look at what went wrong."), run.refetch()))}>
              <ThumbsDown /> Bad result
            </Act>
          </div>
        )}
        {active && (
          <div className="card stack">
            <DropTextarea className="input" rows={2} value={reply} onChange={setReply} placeholder={id.startsWith("loop_") ? "Steer the loop…" : "Tell the team something…"} aria-label="Message to the run" />
            <div className="row">
              {!id.startsWith("loop_") && <Seg value={mode} onChange={setMode} options={[{ value: "steer", label: "Steer now" }, { value: "queue", label: "After this step" }, { value: "interrupt", label: "Interrupt" }]} />}
              <span className="grow" />
              <Act
                className="btn primary sm"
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

function RunItemView({ it, name, runId, botEmoji }: { it: RunItem; name: (b?: string) => string; runId: string; botEmoji: (b: string) => string | undefined }) {
  switch (it.kind) {
    case "message":
      return (
        <div className="msg">
          {it.bot ? <Avatar bot={{ id: it.bot, emoji: botEmoji(it.bot) }} /> : <span className="ava"><Cloud style={{ width: 18, height: 18 }} /></span>}
          <div className="body">
            <div className="who" style={nameStyle(it.bot)}>
              <span className="who-name">{name(it.bot) || "Team"}</span>
            </div>
            <div className="text">
              <Markdown text={it.text ?? ""} />
            </div>
          </div>
        </div>
      );
    case "handoff":
      return (
        <div className="handoff">
          <span>
            {name(it.bot)} → {name(it.to)}
            {it.text ? `: ${it.text.slice(0, 80)}` : ""}
          </span>
        </div>
      );
    case "activity":
      return (
        <div className="worklog">
          <div className="step">
            <div className="head">
              <span className="lbl">{it.text}</span>
            </div>
          </div>
        </div>
      );
    case "approval":
      return (
        <div className="approval">
          <div className="q">
            <ShieldAlert /> {it.text}
          </div>
          {it.toolUseId && (
            <div className="row" style={{ marginTop: 6 }}>
              <Act className="btn sm dark" onClick={() => post(`/runs/${enc(runId)}/confirm`, { toolUseId: it.toolUseId, allow: true })}>
                Allow
              </Act>
              <Act className="btn sm" onClick={() => post(`/runs/${enc(runId)}/confirm`, { toolUseId: it.toolUseId, allow: false })}>
                Deny
              </Act>
            </div>
          )}
        </div>
      );
    case "status":
      return <div className="notice">{it.status}{it.text ? `: ${it.text}` : ""}</div>;
    case "loop":
      return <div className="notice"><Repeat /> {it.loop?.phase === "plan" ? "Plan ready" : it.loop?.achieved ? `Goal achieved after loop ${it.loop.n}` : `Loop ${it.loop?.n}/${it.loop?.maxLoops} ${it.loop?.phase ?? ""}`}{it.text ? `: ${it.text}` : ""}</div>;
    default:
      return null;
  }
}
