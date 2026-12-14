import { useQuery } from "@tanstack/react-query";
import { Briefcase, ChevronRight } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { enc, get, post } from "../api.ts";
import { useChats } from "../queries.ts";
import type { RunItem } from "../types.ts";
import { Act, Empty, Field, Loading, Page, StatusPill, ago, toast } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";
import { OpenInEditor } from "./Editor.tsx";

/** Delegated office work (server: delegate.ts). */
interface CellChange {
  sheet: string;
  cell: string;
  before: string;
  after: string;
}
interface Task {
  runId: string;
  chatId: string;
  folder: string;
  task: string;
  createdAt: string;
  status: string;
  title: string | null;
  delivery?: {
    at: string;
    status: string;
    summary: string;
    discrepancies: { issue: string; source?: string; page?: string | number; detail?: string }[];
    files: { path: string; change: "changed" | "added" | "removed" | "skipped"; reason?: string; cells?: CellChange[]; moreCells?: number; cellError?: string }[];
  };
  undo?: { at: string; restored: string[]; moved: string[]; skipped: string[] };
}

const ACTIVE = ["queued", "running", "waiting"];

const editable = (p: string) => /\.(docx|xlsx|pptx|odt|ods|odp|csv|txt)$/i.test(p);

export function Tasks() {
  const list = useQuery({ queryKey: ["office-tasks"], queryFn: () => get<{ tasks: Task[]; folders: string[] }>("/office/tasks"), refetchInterval: 5000 });
  const chats = useChats();
  const [, go] = useLocation();
  const [chatId, setChatId] = useState("");
  const [folder, setFolder] = useState("");
  const [task, setTask] = useState("");
  const team = chats.data?.find((c) => c.id === chatId);
  return (
    <Page title="Tasks" heading={<div className="page-head"><h1>Tasks</h1></div>}>
      <section className="card">
        <h3>Delegate a task</h3>
        <Field label="Team">
          <select value={chatId} onChange={(e) => (setChatId(e.target.value), setFolder(folder || (chats.data?.find((c) => c.id === e.target.value)?.title ?? "")))}>
            <option value="">Choose a team…</option>
            {chats.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Folder in AI Workspace" hint="The team works on every file in this folder. A new name makes a new folder.">
          <input list="office-folders" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder={team?.title ?? "Bookkeeping"} />
          <datalist id="office-folders">{list.data?.folders.map((f) => <option key={f} value={f} />)}</datalist>
        </Field>
        <Field label="Task">
          <textarea rows={5} value={task} onChange={(e) => setTask(e.target.value)} placeholder="New information and what to do with it, e.g. 'Book the March bank statement into accounts.xlsx and check it against the ledger and the invoices.'" />
        </Field>
        <Act
          className="btn primary"
          disabled={!chatId || !folder.trim() || !task.trim()}
          onClick={async () => {
            const r = await post<{ runId: string }>("/office/tasks", { chatId, folder: folder.trim(), task });
            setTask("");
            toast("Delegated");
            go(`/tasks/${r.runId}`);
          }}
        >
          Delegate
        </Act>
      </section>
      {!list.data ? (
        <Loading error={list.error} />
      ) : !list.data.tasks.length ? (
        <Empty icon={<Briefcase />} title="No delegated tasks yet">Give a team a task above and watch it work through the files.</Empty>
      ) : (
        <div className="list">
          {list.data.tasks.map((t) => (
            <Link key={t.runId} href={`/tasks/${t.runId}`} className="item">
              <Briefcase />
              <span className="main-col">
                <span className="t">{t.title ?? t.task.slice(0, 80)}</span>
                <span className="s">
                  {t.folder} · {ago(t.createdAt)}
                  {t.delivery ? ` · ${t.delivery.files.length} file(s) changed, ${t.delivery.discrepancies.length} discrepanc${t.delivery.discrepancies.length === 1 ? "y" : "ies"}` : ""}
                  {t.undo ? " · undone" : ""}
                </span>
              </span>
              <StatusPill status={t.status} />
              <ChevronRight />
            </Link>
          ))}
        </div>
      )}
    </Page>
  );
}

/** The live step feed of the run (its own stream), then the delivery card. */
export function TaskView({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["office-task", id], queryFn: () => get<Task>(`/office/tasks/${enc(id)}`), refetchInterval: (s) => (s.state.data && !ACTIVE.includes(s.state.data.status) && s.state.data.delivery ? false : 3000) });
  const [items, setItems] = useState<(RunItem & { seq: number })[]>([]);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const es = new EventSource(`/runs/${enc(id)}/stream`, { withCredentials: true });
    es.onmessage = (m) => {
      const it = JSON.parse(m.data) as RunItem;
      const seq = Number(m.lastEventId) || 0;
      setItems((cur) => (cur.some((c) => c.seq === seq && seq) ? cur : [...cur, { ...it, seq }]));
    };
    return () => es.close();
  }, [id]);
  const t = q.data;
  const active = t && ACTIVE.includes(t.status);
  useEffect(() => {
    if (active) end.current?.scrollIntoView({ block: "end" });
  }, [items.length, active]);
  if (!t) return <Page title="Task" back="/tasks"><Loading error={q.error} /></Page>;
  const steps = items.filter((i) => i.kind === "activity" || (i.kind === "message" && i.text));
  return (
    <Page
      title={t.title ?? "Task"}
      sub={t.folder}
      back="/tasks"
      actions={
        <>
          <StatusPill status={t.status} />
          {active && (
            <Act className="btn sm danger" confirm="Stop this task?" onClick={() => post(`/runs/${enc(id)}/stop`).then(() => q.refetch())}>
              Stop
            </Act>
          )}
        </>
      }
    >
      <section className="card">
        <p style={{ whiteSpace: "pre-wrap" }}>{t.task}</p>
      </section>
      {t.delivery && <DeliveryCard t={t} onUndo={() => post(`/office/tasks/${enc(id)}/undo`).then(() => q.refetch())} />}
      <section className="card">
        <h3>Steps</h3>
        <ol className="steps" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {steps.map((s, i) => (
            <li key={s.seq || s.id} style={{ padding: "4px 0", opacity: s.kind === "activity" ? 0.8 : 1 }}>
              {s.kind === "activity" ? (
                <span>
                  {active && i === steps.length - 1 ? "◌ " : "✓ "}
                  {s.text}
                </span>
              ) : (
                <Markdown text={s.text ?? ""} />
              )}
            </li>
          ))}
          {!steps.length && <li>{active ? "Starting…" : "No steps recorded."}</li>}
        </ol>
        <div ref={end} />
        <Link href={`/runs/${id}`}>Full run view</Link>
      </section>
    </Page>
  );
}

function DeliveryCard({ t, onUndo }: { t: Task; onUndo: () => Promise<unknown> }) {
  const d = t.delivery!;
  return (
    <section className="card">
      <h3>Delivery</h3>
      {d.summary ? <Markdown text={d.summary} /> : <p>The team ended without a report ({d.status}).</p>}
      {!!d.discrepancies.length && (
        <>
          <h4>Discrepancies</h4>
          <ul>
            {d.discrepancies.map((x, i) => (
              <li key={i}>
                <b>{x.issue}</b>
                {x.source ? ` (${x.source}${x.page !== undefined ? `, page ${x.page}` : ""})` : ""}
                {x.detail ? `: ${x.detail}` : ""}
              </li>
            ))}
          </ul>
        </>
      )}
      <h4>Changed files</h4>
      {!d.files.length && <p>No files changed.</p>}
      {d.files.map((f) => (
        <details key={f.path}>
          <summary>
            {f.path} <small>({f.change}{f.reason ? `: ${f.reason}` : ""}{f.cells ? `, ${f.cells.length + (f.moreCells ?? 0)} cell(s)` : ""})</small>
            {f.change !== "removed" && editable(f.path) && <> <OpenInEditor path={`/${t.folder}/${f.path}`.replace(/\/+/g, "/")} /></>}
          </summary>
          {f.cellError && <p><small>No cell view: {f.cellError}</small></p>}
          {f.cells && (
            <table className="cells">
              <thead>
                <tr>
                  <th>Cell</th>
                  <th>Before</th>
                  <th>After</th>
                </tr>
              </thead>
              <tbody>
                {f.cells.map((c) => (
                  <tr key={`${c.sheet}!${c.cell}`}>
                    <td>{`${c.sheet}!${c.cell}`}</td>
                    <td>{c.before}</td>
                    <td>{c.after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!!f.moreCells && <small>and {f.moreCells} more</small>}
        </details>
      ))}
      {t.undo ? (
        <p>
          Undone {ago(t.undo.at)}: {t.undo.restored.length} restored, {t.undo.moved.length} new file(s) moved out
          {t.undo.skipped.length ? `; left alone because they changed since: ${t.undo.skipped.join(", ")}` : ""}.
        </p>
      ) : (
        !!d.files.length && (
          <Act className="btn danger" confirm="Put every file this task changed back as it was?" onClick={onUndo}>
            Undo all
          </Act>
        )
      )}
    </section>
  );
}
