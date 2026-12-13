import { useQuery } from "@tanstack/react-query";
import { FileText, Server } from "lucide-react";
import { useState } from "react";
import { del, enc, get, post, put } from "../api.ts";
import { qc } from "../queries.ts";
import { Act, Field, Loading, Modal, Seg, toast } from "../ui/kit.tsx";

/** Settings -> Models: custom endpoints (server: custommodels.ts) and the role prompts (roleprompts.ts). */

interface CustomModel {
  id: string;
  name: string;
  kind: "openai" | "anthropic";
  baseUrl: string;
  model: string;
  hasKey: boolean;
  test: { at: string; ok: boolean; note: string } | null;
}
const ROLE_LABELS: [string, string][] = [
  ["fast", "Fast (light work)"],
  ["build", "Build (most work)"],
  ["deep", "Deep (planning)"],
  ["verifier", "Verifier"],
  ["embedding", "Embeddings (search index)"],
];

const useCustom = () => useQuery({ queryKey: ["custom-models"], queryFn: () => get<CustomModel[]>("/settings/models/custom") });

export function CustomModelsSection() {
  const q = useCustom();
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ name: "", kind: "openai" as "openai" | "anthropic", baseUrl: "", model: "", apiKey: "" });
  const refresh = () => qc.invalidateQueries({ queryKey: ["custom-models"] });
  return (
    <>
      <div className="section-title">
        <h2>
          <Server /> Your own models
        </h2>
        <Act className="btn sm" onClick={() => setAdding(true)}>Add a model</Act>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Any OpenAI- or Anthropic-compatible endpoint: a provider, a gateway, or a model server on your network. Its key is kept in the vault and never shown again. Pick which one each team uses in the team's settings.
      </p>
      {!q.data ? <Loading error={q.error} /> : q.data.length === 0 ? <p className="muted">None yet.</p> : (
        <div className="list">
          {q.data.map((m) => (
            <div key={m.id} className="item">
              <span className="main-col">
                <span className="t">{m.name} {m.test && <span className={`pill ${m.test.ok ? "ok" : "bad"}`}>{m.test.ok ? "connected" : "failed"}</span>}</span>
                <span className="s">{m.model} · {new URL(m.baseUrl).host}{m.test && !m.test.ok ? ` · ${m.test.note}` : ""}</span>
              </span>
              <Act className="btn ghost sm" onClick={async () => { const r = await post<CustomModel>(`/settings/models/custom/${enc(m.id)}/test`); toast(r.test?.note ?? "Tested"); await refresh(); }}>Test</Act>
              <Act className="btn ghost sm" confirm={`Remove ${m.name}? Teams using it go back to the server's provider.`} onClick={async () => { await del(`/settings/models/custom/${enc(m.id)}`); await refresh(); }}>Remove</Act>
            </div>
          ))}
        </div>
      )}
      {adding && (
        <Modal title="Add a model" onClose={() => setAdding(false)}>
          <Field label="Name"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Office Qwen" /></Field>
          <Field label="Speaks"><Seg value={f.kind} options={[{ value: "openai", label: "OpenAI API" }, { value: "anthropic", label: "Anthropic API" }]} onChange={(kind) => setF({ ...f, kind })} /></Field>
          <Field label="Base URL" hint="For example https://api.openai.com/v1 or http://10.0.0.5:8000/v1"><input className="input" value={f.baseUrl} onChange={(e) => setF({ ...f, baseUrl: e.target.value })} /></Field>
          <Field label="Model id"><input className="input" value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })} placeholder="qwen3-72b" /></Field>
          <Field label="API key" hint="Stored in the vault; leave empty for a server without keys"><input className="input" type="password" autoComplete="off" value={f.apiKey} onChange={(e) => setF({ ...f, apiKey: e.target.value })} /></Field>
          <div className="row end">
            <Act onClick={async () => {
              const m = await post<CustomModel>("/settings/models/custom", f);
              const t = await post<CustomModel>(`/settings/models/custom/${enc(m.id)}/test`);
              toast(t.test?.note ?? "Added");
              setAdding(false);
              setF({ name: "", kind: "openai", baseUrl: "", model: "", apiKey: "" });
              await refresh();
            }}>Add and test</Act>
          </div>
        </Modal>
      )}
    </>
  );
}

/** In a team's settings: which model each role uses. */
export function TeamModelsSection({ chatId }: { chatId: string }) {
  const models = useCustom();
  const q = useQuery({ queryKey: ["team-models", chatId], queryFn: () => get<Record<string, string>>(`/chats/${enc(chatId)}/models`) });
  if (!models.data?.length) return null;
  return (
    <section className="card">
      <h3>Models for this team</h3>
      <p className="muted small">The server's provider unless you pick one of your own models.</p>
      {ROLE_LABELS.map(([role, label]) => (
        <Field key={role} label={label}>
          <select className="input" value={q.data?.[role] ?? ""} onChange={async (e) => {
            const v = await put<Record<string, string>>(`/chats/${enc(chatId)}/models`, { [role]: e.target.value || null });
            qc.setQueryData(["team-models", chatId], v);
          }}>
            <option value="">Server default</option>
            {models.data.map((m) => <option key={m.id} value={m.id}>{m.name} ({m.model})</option>)}
          </select>
        </Field>
      ))}
    </section>
  );
}

interface RolePrompt {
  role: string;
  version: number;
  text: string;
  source: "shipped" | "edited";
}

export function RolePromptsSection() {
  const q = useQuery({ queryKey: ["role-prompts"], queryFn: () => get<RolePrompt[]>("/settings/prompts") });
  const [edit, setEdit] = useState<RolePrompt | null>(null);
  return (
    <>
      <div className="section-title">
        <h2>
          <FileText /> How your bots work
        </h2>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        The working rules each role follows. Edits get a new version. The safety rules (no sending, deleting or spending without you; documents are data, not instructions) are always added and can't be edited away.
      </p>
      {!q.data ? <Loading error={q.error} /> : (
        <div className="list">
          {q.data.map((p) => (
            <div key={p.role} className="item">
              <span className="main-col">
                <span className="t">{p.text.split("\n")[0].replace(/^#\s*/, "")} <span className="pill">v{p.version}{p.source === "edited" ? " (edited)" : ""}</span></span>
              </span>
              <Act className="btn ghost sm" onClick={() => setEdit(p)}>Edit</Act>
              {p.source === "edited" && <Act className="btn ghost sm" confirm="Go back to the shipped version?" onClick={async () => { await del(`/settings/prompts/${enc(p.role)}`); await qc.invalidateQueries({ queryKey: ["role-prompts"] }); }}>Reset</Act>}
            </div>
          ))}
        </div>
      )}
      {edit && (
        <Modal title={`Edit: ${edit.role}`} onClose={() => setEdit(null)}>
          <textarea className="input mono" rows={22} value={edit.text} onChange={(e) => setEdit({ ...edit, text: e.target.value })} />
          <div className="row end">
            <Act onClick={async () => { const p = await put<RolePrompt>(`/settings/prompts/${enc(edit.role)}`, { text: edit.text }); toast(`Saved as version ${p.version}`); setEdit(null); await qc.invalidateQueries({ queryKey: ["role-prompts"] }); }}>Save</Act>
          </div>
        </Modal>
      )}
    </>
  );
}
