import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileCheck2, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link } from "wouter";
import { enc, get, post } from "../api.ts";
import { useChats } from "../queries.ts";
import { Act, Empty, Field, Loading, Modal, Page, fileToBase64, toast } from "../ui/kit.tsx";

/**
 * Document integrity (server: integrity.ts, Desk: office/desk/desk/integrity). Packs are the team's document
 * types and rules as YAML; a case is a set of documents and Excel reports checked against one pack. Only a
 * person accepts an exception or approves a case or a pack, here.
 */

interface PackInfo {
  id: string;
  name: string;
  status: "draft" | "approved";
  builtin?: boolean;
  document_types: string[];
  rules: number;
}
interface CaseRow {
  id: string;
  title: string;
  pack_id: string;
  status: string;
  counts?: Record<string, number>;
}
interface Check {
  id: string;
  title: string;
  status: string;
  severity?: string;
  why?: string;
  explain?: string;
  changed?: string[];
  exception?: { by: string; reason: string; valid: boolean } | null;
  detail?: { values?: Record<string, unknown> };
}
interface CaseView extends CaseRow {
  documents: { name: string; version: number; doc_type: string | null; sha256: string }[];
  checks: Check[];
  blockers: { id: string; why: string }[];
  reconciliations: { file: string; counts: Record<string, number> }[];
  approved_by?: string | null;
}

const TONE: Record<string, string> = { pass: "ok", fail: "bad", missing: "warn", stale: "warn", disagree: "bad", not_applicable: "" };

async function download(path: string, name: string) {
  const r = await fetch(path, { credentials: "same-origin", headers: { "x-forge-csrf": "1" } });
  if (!r.ok) return toast(`Couldn't get the file (HTTP ${r.status})`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function Integrity() {
  const qc = useQueryClient();
  const packs = useQuery({ queryKey: ["int-packs"], queryFn: () => get<PackInfo[]>("/integrity/packs") });
  const cases = useQuery({ queryKey: ["int-cases"], queryFn: () => get<CaseRow[]>("/integrity/cases") });
  const [pack, setPack] = useState("");
  const [title, setTitle] = useState("");
  const [yaml, setYaml] = useState<{ id: string; text: string } | null>(null);
  if (packs.error) return <Page title="Integrity"><Loading error={packs.error} /></Page>;
  const usable = packs.data?.filter((p) => p.status === "approved") ?? [];
  return (
    <Page title="Integrity" sub="Cross-check documents and Excel reports, with every value cited" heading={<div className="page-head"><h1>Integrity</h1></div>}>
      <section className="card">
        <h3>New case</h3>
        <p className="muted">A case is one set of documents (for example PI, CI, PL, BL and COO) plus the Excel report built from them.</p>
        <Field label="Checks to use (pack)">
          <select value={pack} onChange={(e) => setPack(e.target.value)}>
            <option value="">Choose…</option>
            {usable.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="Name">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Shipment LNHK2603118" />
        </Field>
        <div className="row end">
          <Act disabled={!pack || !title.trim()} onClick={async () => { await post("/integrity/cases", { pack, title: title.trim() }); setTitle(""); await qc.invalidateQueries({ queryKey: ["int-cases"] }); }}>Create case</Act>
        </div>
      </section>
      <h3>Cases</h3>
      {!cases.data ? <Loading error={cases.error} /> : cases.data.length === 0 ? (
        <Empty icon={<FileCheck2 />} title="No cases yet">Create one above, then add its documents.</Empty>
      ) : (
        <div className="list">
          {cases.data.map((c) => (
            <Link key={c.id} href={`/integrity/${enc(c.id)}`} className="item">
              <ShieldCheck />
              <span className="main-col">
                <span className="t">{c.title} <span className={`pill ${c.status === "approved" ? "ok" : ""}`}>{c.status}</span></span>
                <span className="s">{c.pack_id}{c.counts ? ` · ${c.counts.pass ?? 0} pass, ${(c.counts.fail ?? 0) + (c.counts.missing ?? 0) + (c.counts.disagree ?? 0)} to look at` : ""}</span>
              </span>
              <ChevronRight />
            </Link>
          ))}
        </div>
      )}
      <h3>Packs</h3>
      <p className="muted">A pack is a team's document types, fields and cross-checks, as YAML. A bot can draft one from samples; it stays a draft until you approve it.</p>
      <div className="list">
        {packs.data?.map((p) => (
          <div key={p.id} className="item">
            <span className="main-col">
              <span className="t">{p.name} <span className={`pill ${p.status === "approved" ? "ok" : "warn"}`}>{p.builtin ? "example" : p.status}</span></span>
              <span className="s">{p.document_types.join(", ")} · {p.rules} checks</span>
            </span>
            <Act className="btn ghost" onClick={async () => setYaml({ id: p.id, text: (await get<{ yaml: string }>(`/integrity/packs/${enc(p.id)}`)).yaml })}>{p.builtin ? "View" : "Edit"}</Act>
            {p.status === "draft" && <Act confirm={`Approve "${p.name}" so cases can use it?`} onClick={async () => { await post(`/integrity/packs/${enc(p.id)}/approve`); await qc.invalidateQueries({ queryKey: ["int-packs"] }); }}>Approve</Act>}
          </div>
        ))}
      </div>
      <div className="row end">
        <Act className="btn ghost" onClick={() => setYaml({ id: "", text: "id: my-pack\nname: My documents\ndocument_types: []\nrules: []\n" })}>New pack</Act>
      </div>
      {yaml && (
        <Modal title={yaml.id || "New pack"} onClose={() => setYaml(null)}>
          <textarea className="input mono" rows={22} value={yaml.text} onChange={(e) => setYaml({ ...yaml, text: e.target.value })} spellCheck={false} />
          <div className="row end">
            <Act onClick={async () => { const r = await post<{ status: string }>("/integrity/packs", { yaml: yaml.text }); toast(r.status === "approved" ? "Saved" : "Saved as a draft"); setYaml(null); await qc.invalidateQueries({ queryKey: ["int-packs"] }); }}>Save</Act>
          </div>
        </Modal>
      )}
    </Page>
  );
}

export function IntegrityCase({ id }: { id: string }) {
  const qc = useQueryClient();
  const chats = useChats();
  const q = useQuery({ queryKey: ["int-case", id], queryFn: () => get<CaseView>(`/integrity/cases/${enc(id)}`) });
  const [chat, setChat] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["int-case", id] });
  if (!q.data) return <Page title="Case" back="/integrity"><Loading error={q.error} /></Page>;
  const c = q.data;
  const open = c.checks.filter((x) => x.status !== "pass" && x.status !== "not_applicable");
  const base = `/integrity/cases/${enc(id)}`;
  return (
    <Page title={c.title} back="/integrity" sub={`${c.pack_id} · ${c.status}${c.approved_by ? ` approved by ${c.approved_by}` : ""}`}>
      <section className="card">
        <div className="row between">
          <h3>{c.blockers.length === 0 ? "Everything checks out" : `${c.blockers.length} to look at`}</h3>
          <Act disabled={c.blockers.length > 0 || c.status === "approved"} confirm="Approve this case? Your name goes on it in the ledger." onClick={async () => { await post(`${base}/approve`); await refresh(); }}>Approve case</Act>
        </div>
        <div className="row">
          <label className="btn ghost">
            Add documents
            <input type="file" multiple accept=".pdf,.xlsx" hidden onChange={async (e) => {
              for (const f of Array.from(e.target.files ?? [])) await post(`${base}/documents`, { name: f.name, data: await fileToBase64(f) });
              await post(`${base}/check`);
              await refresh();
            }} />
          </label>
          <Act className="btn ghost" onClick={async () => { await post(`${base}/check`); await refresh(); }}>Check again</Act>
          <Act className="btn ghost" onClick={() => download(`${base}/report/pdf`, `${id}-integrity.pdf`)}>Report (PDF)</Act>
          <Act className="btn ghost" onClick={() => download(`${base}/report/xlsx`, `${id}-integrity.xlsx`)}>Report (Excel)</Act>
        </div>
      </section>
      {open.length > 0 && (
        <section className="card">
          <h3>To look at</h3>
          {open.map((x) => (
            <div key={x.id} className="check-row">
              <div className="row between">
                <strong>{x.title}</strong>
                <span className={`pill ${TONE[x.status] ?? ""}`}>{x.exception?.valid ? "accepted" : x.status}</span>
              </div>
              <p className="muted">{x.why ?? x.explain}{x.changed?.length ? ` (changed: ${x.changed.join(", ")})` : ""}</p>
              {x.detail?.values && <pre className="mono small">{JSON.stringify(x.detail.values, null, 1).slice(0, 800)}</pre>}
              {x.exception?.valid ? <p className="muted">Accepted by {x.exception.by}: {x.exception.reason}</p> : (
                <Act className="btn ghost" onClick={async () => {
                  const reason = prompt("Why is this acceptable? (your name and reason go in the ledger)") ?? "";
                  if (reason.trim().length < 10) return toast("Say why in a sentence (at least 10 characters)");
                  await post(`${base}/exceptions`, { check: x.id, reason: reason.trim() });
                  await refresh();
                }}>Accept with a reason</Act>
              )}
            </div>
          ))}
          <div className="row">
            <select value={chat} onChange={(e) => setChat(e.target.value)}>
              <option value="">Send these to a team's board…</option>
              {chats.data?.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
            </select>
            <Act disabled={!chat} onClick={async () => { const r = await post<{ created: number[] }>(`/chats/${enc(chat)}/integrity/${enc(id)}/review-tasks`); toast(`${r.created.length} decision cards on the board`); }}>Send</Act>
          </div>
        </section>
      )}
      <section className="card">
        <h3>Documents</h3>
        {c.documents.length === 0 ? <p className="muted">None yet. Add the PDFs and the Excel report.</p> : (
          <table className="grid">
            <tbody>
              {c.documents.map((d) => (
                <tr key={d.name}><td>{d.name}</td><td>{d.doc_type ?? "?"}</td><td>v{d.version}</td><td className="mono small" title={d.sha256}>{d.sha256.slice(0, 12)}</td></tr>
              ))}
            </tbody>
          </table>
        )}
        {c.reconciliations.map((r) => (
          <div key={r.file} className="row between">
            <span>{r.file}: {r.counts.match ?? 0} cells match, {(r.counts.mismatch ?? 0) + (r.counts.missing_source ?? 0)} don't</span>
            <Act className="btn ghost" onClick={() => download(`${base}/annotated?name=${enc(r.file)}`, r.file.replace(/\.xlsx$/, "-checked.xlsx"))}>Annotated copy</Act>
          </div>
        ))}
      </section>
      <section className="card">
        <h3>All checks</h3>
        {c.checks.map((x) => (
          <div key={x.id} className="row between"><span>{x.title}</span><span className={`pill ${TONE[x.status] ?? ""}`}>{x.status}</span></div>
        ))}
      </section>
    </Page>
  );
}
