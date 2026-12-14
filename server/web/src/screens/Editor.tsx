import { useQuery } from "@tanstack/react-query";
import { FilePen, Users } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useSearch } from "wouter";
import { get, post, put } from "../api.ts";
import { qc } from "../queries.ts";
import { Act, Field, Loading, toast } from "../ui/kit.tsx";

/** Live co-editing (server: coedit.ts): the ONLYOFFICE editor for one file, who is in it, and its settings. */

interface Session {
  id: string;
  path: string;
  status: string;
  editors: { id: string; name: string }[];
  queued: number;
  note: string | null;
  versions: number;
}
interface Opened {
  apiJs: string;
  sessionId: string;
  config: Record<string, unknown>;
}

declare global {
  interface Window {
    DocsAPI?: { DocEditor: new (id: string, config: Record<string, unknown>) => { destroyEditor?: () => void } };
  }
}

function loadScript(src: string): Promise<void> {
  const have = document.querySelector(`script[data-oo="${src}"]`);
  if (have && window.DocsAPI) return Promise.resolve();
  return new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = src;
    s.dataset.oo = src;
    s.onload = () => ok();
    s.onerror = () => fail(new Error("Couldn't load ONLYOFFICE Docs: check its URL in Settings"));
    document.head.appendChild(s);
  });
}

/** A link to open a file from the shared folder in the live editor. */
export function OpenInEditor({ path, className = "btn ghost sm" }: { path: string; className?: string }) {
  return (
    <Link href={`/editor?path=${encodeURIComponent(path)}`} className={className}>
      <FilePen size={14} /> Open in editor
    </Link>
  );
}

export function Presence({ path }: { path: string }) {
  const q = useQuery({ queryKey: ["coedit-sessions", path], queryFn: () => get<{ sessions: Session[] }>(`/coedit/sessions?path=${encodeURIComponent(path)}`), refetchInterval: 10_000 });
  const s = q.data?.sessions.find((x) => x.status === "open") ?? q.data?.sessions[0];
  if (!s) return null;
  return (
    <p className="small muted" style={{ margin: "4px 0" }}>
      <Users size={14} /> {s.status === "open" ? (s.editors.length ? `Editing now: ${s.editors.map((e) => e.name).join(", ")}` : "Open, nobody in it yet") : `Last session ${s.status}`}
      {s.queued ? ` · ${s.queued} bot change(s) wait for the editors to close` : ""}
      {s.note ? ` · ${s.note}` : ""}
    </p>
  );
}

export function EditorScreen() {
  const params = new URLSearchParams(useSearch());
  const path = params.get("path") ?? "";
  const [err, setErr] = useState<string | null>(null);
  const holder = useRef<{ destroyEditor?: () => void } | null>(null);
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const o = await post<Opened>("/coedit/open", { path });
        await loadScript(o.apiJs);
        if (!alive || !window.DocsAPI) return;
        holder.current = new window.DocsAPI.DocEditor("oo-editor", { ...o.config, width: "100%", height: "100%" });
      } catch (e) {
        setErr((e as Error).message);
      }
    })();
    return () => {
      alive = false;
      holder.current?.destroyEditor?.();
    };
  }, [path]);
  return (
    <div className="page" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <h2 style={{ margin: "4px 0" }}>{path.split("/").pop()}</h2>
      <Presence path={path} />
      {err ? <div className="empty err">{err}</div> : <div style={{ flex: 1, minHeight: 480 }}><div id="oo-editor" /></div>}
    </div>
  );
}

interface EditorView {
  url: string | null;
  internalUrl: string | null;
  callbackUrl: string | null;
  hasSecret: boolean;
  ready: boolean;
}

export function EditorSettingsSection() {
  const q = useQuery({ queryKey: ["editor-settings"], queryFn: () => get<EditorView>("/settings/office/editor") });
  const [f, setF] = useState({ url: "", internalUrl: "", callbackUrl: "", jwtSecret: "" });
  if (!q.data) return <Loading error={q.error} />;
  return (
    <>
      <div className="section-title">
        <h2>
          <FilePen /> Live editor
        </h2>
        <span className={`pill ${q.data.ready ? "ok" : "bad"}`}>{q.data.ready ? "ready" : "not set up"}</span>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        People and bots edit the same document live in ONLYOFFICE Docs. The JWT secret is the one ONLYOFFICE runs with (JWT_SECRET); it is kept in the vault and never shown again.
      </p>
      <Field label="ONLYOFFICE Docs URL (as browsers reach it)"><input className="input" placeholder={q.data.url ?? "https://office.example.com/ds"} value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} /></Field>
      <Field label="ONLYOFFICE Docs URL (as Forge reaches it)" hint="Optional; for example http://onlyoffice"><input className="input" placeholder={q.data.internalUrl ?? ""} value={f.internalUrl} onChange={(e) => setF({ ...f, internalUrl: e.target.value })} /></Field>
      <Field label="Forge URL (as ONLYOFFICE reaches it)" hint="For file downloads and save callbacks, for example http://forge:8787"><input className="input" placeholder={q.data.callbackUrl ?? ""} value={f.callbackUrl} onChange={(e) => setF({ ...f, callbackUrl: e.target.value })} /></Field>
      <Field label="JWT secret" hint={q.data.hasSecret ? "Saved. Enter a new one to replace it." : "Required"}><input className="input" type="password" autoComplete="off" value={f.jwtSecret} onChange={(e) => setF({ ...f, jwtSecret: e.target.value })} /></Field>
      <div className="row end">
        <Act onClick={async () => {
          qc.setQueryData(["editor-settings"], await put<EditorView>("/settings/office/editor", f));
          setF({ url: "", internalUrl: "", callbackUrl: "", jwtSecret: "" });
          toast("Saved");
        }}>Save</Act>
      </div>
    </>
  );
}
