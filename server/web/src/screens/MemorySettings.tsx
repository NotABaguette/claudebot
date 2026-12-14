import { useQuery } from "@tanstack/react-query";
import { Brain, Database } from "lucide-react";
import { useState } from "react";
import { del, get, patch, post, put } from "../api.ts";
import { qc } from "../queries.ts";
import { Act, Field, Loading, Modal, Seg, toast } from "../ui/kit.tsx";

/** Settings -> Memory: typed durable facts (server: facts.ts) and the Nextcloud file index (fileindex.ts). */

type Kind = "profile" | "behavior" | "workstream" | "world";
interface Fact {
  id: string;
  kind: Kind;
  scope: "user" | "team" | "bot";
  owner: string;
  subject: string | null;
  entityType: string | null;
  text: string;
  date: string | null;
  source: string;
  updatedAt: string;
}
const KIND_LABELS: Record<Kind, string> = { profile: "About you", behavior: "Standing rules", workstream: "Workstreams", world: "People, orgs, places" };
const SCOPE_LABELS = { user: "you (every team)", team: "team", bot: "one bot" };

export function MemoryFactsSection() {
  const [kind, setKind] = useState<Kind>("profile");
  const q = useQuery({ queryKey: ["facts", kind], queryFn: () => get<{ facts: Fact[] }>(`/memory/facts?kind=${kind}`) });
  const [edit, setEdit] = useState<Partial<Fact> | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["facts"] });
  return (
    <>
      <div className="section-title">
        <h2>
          <Brain /> Memory
        </h2>
        <Act className="btn sm" onClick={() => setEdit({ kind, scope: "user", text: "" })}>Add a fact</Act>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        What your bots remember: short facts they and you wrote down. Bots see your facts, their own team's and their own, never another team's. Correct or remove anything here.
      </p>
      <Seg value={kind} options={(Object.keys(KIND_LABELS) as Kind[]).map((k) => ({ value: k, label: KIND_LABELS[k] }))} onChange={setKind} />
      {!q.data ? <Loading error={q.error} /> : q.data.facts.length === 0 ? <p className="muted">Nothing yet.</p> : (
        <div className="list">
          {q.data.facts.map((f) => (
            <div key={f.id} className="item">
              <span className="main-col">
                <span className="t">{f.subject ? <b>{f.subject}: </b> : null}{f.date ? `${f.date} · ` : ""}{f.text}</span>
                <span className="s">{SCOPE_LABELS[f.scope]}{f.scope !== "user" ? ` ${f.owner}` : ""}{f.entityType ? ` · ${f.entityType}` : ""} · by {f.source} · {f.updatedAt.slice(0, 10)}</span>
              </span>
              <Act className="btn ghost sm" onClick={() => setEdit(f)}>Edit</Act>
              <Act className="btn ghost sm" confirm="Forget this fact? Bots won't see it again." onClick={async () => { await del(`/memory/facts/${f.id}`); await refresh(); }}>Forget</Act>
            </div>
          ))}
        </div>
      )}
      {edit && (
        <Modal title={edit.id ? "Edit fact" : "Add a fact"} onClose={() => setEdit(null)}>
          {!edit.id && <Field label="Kind"><Seg value={(edit.kind ?? "profile") as Kind} options={(Object.keys(KIND_LABELS) as Kind[]).map((k) => ({ value: k, label: KIND_LABELS[k] }))} onChange={(k) => setEdit({ ...edit, kind: k, scope: k === "workstream" || k === "world" ? edit.scope : "user" })} /></Field>}
          {(edit.kind === "workstream" || edit.kind === "world") && (
            <Field label={edit.kind === "world" ? "Name" : "Project"}><input className="input" value={edit.subject ?? ""} onChange={(e) => setEdit({ ...edit, subject: e.target.value })} /></Field>
          )}
          {edit.kind === "world" && (
            <Field label="Type"><Seg value={(edit.entityType ?? "person") as string} options={["person", "org", "place", "other"].map((v) => ({ value: v, label: v }))} onChange={(v) => setEdit({ ...edit, entityType: v })} /></Field>
          )}
          {edit.kind === "workstream" && <Field label="Date"><input className="input" type="date" value={edit.date ?? ""} onChange={(e) => setEdit({ ...edit, date: e.target.value })} /></Field>}
          {!edit.id && (edit.kind === "workstream" || edit.kind === "world") && (
            <Field label="Team (chat id)" hint="Workstreams and people usually belong to one team; leave empty to share with every team."><input className="input" value={edit.owner ?? ""} onChange={(e) => setEdit({ ...edit, owner: e.target.value, scope: e.target.value ? "team" : "user" })} /></Field>
          )}
          <Field label="Fact" hint="One short fact. Never passwords or keys."><textarea className="input" rows={3} value={edit.text ?? ""} onChange={(e) => setEdit({ ...edit, text: e.target.value })} /></Field>
          <div className="row end">
            <Act onClick={async () => {
              const body = { kind: edit.kind, scope: edit.scope, owner: edit.owner, subject: edit.subject, entityType: edit.entityType, date: edit.date, text: edit.text };
              if (edit.id) await patch(`/memory/facts/${edit.id}`, body);
              else await post("/memory/facts", body);
              setEdit(null);
              toast("Saved");
              await refresh();
            }}>Save</Act>
          </div>
        </Modal>
      )}
    </>
  );
}

interface IndexView {
  configured: boolean;
  intervalMin: number;
  embeddingModel: string | null;
  status: { files: number; chunks: number; errors: number; embeddings: Record<string, number>; recent_errors: { path: string; error: string }[]; last_refresh: Record<string, unknown> | null; refreshing: boolean } | null;
  error?: string;
}

export function FileIndexSection() {
  const q = useQuery({ queryKey: ["file-index"], queryFn: () => get<IndexView>("/memory/index") });
  const models = useQuery({ queryKey: ["custom-models"], queryFn: () => get<{ id: string; name: string; model: string; kind: string }[]>("/settings/models/custom") });
  const s = q.data?.status;
  return (
    <>
      <div className="section-title">
        <h2>
          <Database /> File index
        </h2>
        {q.data?.configured && <Act className="btn sm" onClick={async () => { const r = await post<Record<string, unknown>>("/memory/index/refresh"); toast(r.busy ? "Already refreshing" : `Indexed ${r.indexed ?? 0} file(s)`); await qc.invalidateQueries({ queryKey: ["file-index"] }); }}>Refresh now</Act>}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Bots search inside the shared Nextcloud folder with office_search and cite the file, page, sheet and cell. Only changed files are re-read{q.data?.intervalMin ? `, every ${q.data.intervalMin} minutes` : ""}.
      </p>
      {!q.data ? <Loading error={q.error} /> : !q.data.configured ? <p className="muted">Office is not set up on this server (FORGE_DESK_URL).</p> : (
        <>
          {q.data.error && <p className="err small">{q.data.error}</p>}
          {s && (
            <p className="small">
              {s.files} file(s), {s.chunks} snippet(s){s.errors ? `, ${s.errors} unreadable` : ""}
              {s.last_refresh ? ` · last refresh ${String(s.last_refresh.at ?? "").replace("T", " ").slice(0, 16)} UTC` : " · not refreshed yet"}
              {s.refreshing ? " · refreshing…" : ""}
            </p>
          )}
          {!!s?.recent_errors?.length && <details><summary className="small">Files it could not read</summary>{s.recent_errors.map((e) => <div key={e.path} className="small muted">{e.path}: {e.error}</div>)}</details>}
          <Field label="Search by meaning with" hint="An OpenAI-compatible embedding model from Your own models. Without one, search is by keywords.">
            <select className="input" value={models.data?.find((m) => m.model === q.data?.embeddingModel)?.id ?? ""} onChange={async (e) => {
              qc.setQueryData(["file-index"], await put<IndexView>("/memory/index/embedding", { modelId: e.target.value || null }));
            }}>
              <option value="">Keywords only</option>
              {(models.data ?? []).filter((m) => m.kind === "openai").map((m) => <option key={m.id} value={m.id}>{m.name} ({m.model})</option>)}
            </select>
          </Field>
        </>
      )}
    </>
  );
}
