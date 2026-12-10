import { useQuery } from "@tanstack/react-query";
import { FileText, Pencil, Plus, ScrollText, Trash2, User, Users } from "lucide-react";
import { useState } from "react";
import { Link } from "wouter";
import { del, enc, get, put } from "../api.ts";
import { botMap, qc, useBots } from "../queries.ts";
import type { MemoryScope } from "../types.ts";
import { Avatar } from "../ui/Avatar.tsx";
import { Act, Field, Loading, Modal, Page, toast } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";

/** Which file is open: a scope (and bot), and a path; no path means a new file. */
type Open = { scope: MemoryScope; path?: string };

const CHARTER = "/charter.md";
const size = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);
const where = (s: MemoryScope) => `scope=${s.scope}${s.botId ? `&bot=${enc(s.botId)}` : ""}`;
/** The folder name the bots use for this scope in their memory tool. */
const folder = (s: MemoryScope) => (s.scope === "shared" ? "shared/" : s.scope === "user" ? "user/" : "mine/");

/**
 * A team's memory: what the team shares, what each bot keeps for itself, and what every bot knows about you.
 * These are the same files the bots read at the start of a reply and write with their memory tool.
 */
export function Memory({ chatId }: { chatId: string }) {
  const view = useQuery({ queryKey: ["memory", chatId], queryFn: () => get<{ scopes: MemoryScope[] }>(`/chats/${enc(chatId)}/memory`) });
  const bots = useBots();
  const map = botMap(bots.data);
  const [open, setOpen] = useState<Open | null>(null);
  const scopes = view.data?.scopes ?? [];
  const team = scopes.some((s) => s.scope === "shared");
  return (
    <Page title="Memory" back={`/chats/${chatId}`}>
      <p className="lead-text">
        What {team ? "this team" : "this bot"} keeps between conversations. The bots read these files at the start of every reply and write to them as they work. You can read, correct or remove any of them; every change can be undone in <Link href="/learning">Learning</Link>.
      </p>
      {view.isLoading || view.error ? (
        <Loading error={view.error} />
      ) : (
        scopes.map((s) => (
          <section key={s.scope + (s.botId ?? "")} className="stack">
            <div className="section-title">
              <h2>
                {s.scope === "shared" ? <Users /> : s.scope === "user" ? <User /> : <Avatar bot={map.get(s.botId!)} size="xs" />} {s.title}
              </h2>
              <button className="btn sm" onClick={() => setOpen({ scope: s })}>
                <Plus /> Add a file
              </button>
            </div>
            <p className="muted small" style={{ margin: 0 }}>
              {s.about}
            </p>
            {s.files.length ? (
              <div className="list">
                {s.files.map((f) => (
                  <button key={f.path} className="item" onClick={() => setOpen({ scope: s, path: f.path })}>
                    {f.path === CHARTER ? <ScrollText /> : <FileText />}
                    <span className="main-col">
                      <span className="t">
                        <span className="mono">{f.path.slice(1)}</span>
                        {f.path === CHARTER && s.scope !== "user" && <span className="pill ember">Working agreement</span>}
                      </span>
                    </span>
                    <span className="muted small">{size(f.bytes)}</span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="card tint muted small">{s.scope === "shared" ? "Nothing written down yet. The team fills this in as it works: a plan, findings, decisions." : s.scope === "user" ? "Nothing yet. Bots note your preferences here as they learn them." : "Nothing yet."}</div>
            )}
          </section>
        ))
      )}
      {open && <FileSheet chatId={chatId} open={open} onClose={() => setOpen(null)} />}
    </Page>
  );
}

function FileSheet({ chatId, open, onClose }: { chatId: string; open: Open; onClose: () => void }) {
  const { scope } = open;
  const file = useQuery({
    queryKey: ["memory-file", chatId, scope.scope, scope.botId, open.path],
    queryFn: () => get<{ path: string; content: string }>(`/chats/${enc(chatId)}/memory/file?${where(scope)}&path=${enc(open.path!)}`),
    enabled: !!open.path,
  });
  const [editing, setEditing] = useState(!open.path);
  const [path, setPath] = useState("");
  const [text, setText] = useState<string | null>(null);
  const content = text ?? file.data?.content ?? "";
  const done = async () => {
    await qc.invalidateQueries({ queryKey: ["memory", chatId] });
    await qc.invalidateQueries({ queryKey: ["memory-file", chatId] });
  };
  const save = async () => {
    const p = open.path ?? `/${path.trim().replace(/^\/+/, "")}`;
    if (p.length < 2) throw new Error("Give the file a name, like plan.md");
    if (!content.trim()) throw new Error("The file is empty");
    const r = await put<{ status: string; reason: string | null }>(`/chats/${enc(chatId)}/memory/file`, { scope: scope.scope, botId: scope.botId, path: p, content });
    if (r.status !== "applied") throw new Error(r.reason ?? "Not saved");
    await done();
    toast("Saved");
    onClose();
  };
  return (
    <Modal title={open.path ? <span className="mono">{folder(scope) + open.path.slice(1)}</span> : `New file in “${scope.title}”`} onClose={onClose}>
      {open.path && (file.isLoading || file.error) ? (
        <Loading error={file.error} />
      ) : editing ? (
        <div className="stack">
          {!open.path && (
            <Field label="File name" hint="A short name ending in .md, like plan.md or decisions.md.">
              <input className="input mono" value={path} onChange={(e) => setPath(e.target.value)} placeholder="plan.md" autoFocus maxLength={80} />
            </Field>
          )}
          <Field label="Contents" hint="Plain text or Markdown. The bots read this as written.">
            <textarea className="input mono" rows={14} value={content} onChange={(e) => setText(e.target.value)} autoFocus={!!open.path} />
          </Field>
          <div className="row end">
            <button className="btn" onClick={open.path ? () => (setEditing(false), setText(null)) : onClose}>
              Cancel
            </button>
            <Act className="btn primary" onClick={save}>
              Save
            </Act>
          </div>
        </div>
      ) : (
        <div className="stack">
          <article className="doc memory-doc">
            <Markdown text={content} />
          </article>
          <div className="row">
            <Act
              className="btn ghost danger"
              confirm={`Remove ${open.path!.slice(1)}? You can bring it back from Learning.`}
              onClick={async () => {
                await del(`/chats/${enc(chatId)}/memory/file?${where(scope)}&path=${enc(open.path!)}`);
                await done();
                onClose();
              }}
            >
              <Trash2 /> Remove
            </Act>
            <span className="grow" />
            <button className="btn primary" onClick={() => setEditing(true)}>
              <Pencil /> Edit
            </button>
          </div>
        </div>
      )}
    </Modal>
  );
}
