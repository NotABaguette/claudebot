import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Download, Dumbbell, Package, RotateCw, Sparkles, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { del, enc, get, post, put } from "../api.ts";
import { qc, useChats } from "../queries.ts";
import { Act, Empty, Field, Loading, Modal, Page, Seg, ago, toast } from "../ui/kit.tsx";

interface Skill {
  name: string;
  description: string;
  whenToUse: string;
  origin: "learned" | "pack";
  packId?: string;
  files: string[];
  hasScripts: boolean;
  hasServer: boolean;
  builtIn: boolean;
  versions: number;
  uses: number;
  ups: number;
  downs: number;
}
interface PackSkill {
  name: string;
  description: string;
  path: string;
  files: number;
}
interface PackServer {
  name: string;
  kind: "remote" | "stdio";
  url?: string;
  command?: string;
  note?: string;
}
interface Preview {
  name: string;
  url: string;
  commit?: string;
  skills: PackSkill[];
  servers: PackServer[];
}
interface Pack extends Preview {
  id: string;
  replaced: string[];
  updatedAt: string;
}
interface Problem {
  id: string;
  chat_id: string | null;
  run_id: string | null;
  bot: string | null;
  what: string;
  details: string | null;
  status: string;
  created_at: string;
}
type Mode = "off" | "coach" | "practice";
interface Improve {
  mode: Mode;
  budgetUsd: number;
  autoSkills: boolean;
  autoTools: boolean;
}

const refresh = () => Promise.all([qc.invalidateQueries({ queryKey: ["skills"] }), qc.invalidateQueries({ queryKey: ["packs"] })]);

/** Skills: what the bots know how to do (learned, or installed from a repository), and how they keep getting better at it. */
export function SkillsScreen() {
  const skills = useQuery({ queryKey: ["skills"], queryFn: () => get<Skill[]>("/skills") });
  const packs = useQuery({ queryKey: ["packs"], queryFn: () => get<Pack[]>("/packs") });
  const [installing, setInstalling] = useState(false);
  return (
    <Page
      title="Skills"
      back="/more"
      heading={
        <div className="page-head">
          <h1>Skills</h1>
          <button className="btn sm" onClick={() => setInstalling(true)}>
            <Download /> Install
          </button>
        </div>
      }
    >
      <div className="stack">
        <Practice />
        <Problems />
        <div className="section-title">
          <h2>
            <Sparkles /> Library
          </h2>
        </div>
        {!skills.data ? (
          <Loading error={skills.error} />
        ) : !skills.data.length ? (
          <Empty icon={<Sparkles />} title="No skills yet">
            Bots write skills as they work, and you can install ready-made ones from a GitHub repository.
          </Empty>
        ) : (
          skills.data.map((s) => <SkillCard key={s.name} s={s} pack={packs.data?.find((p) => p.id === s.packId)} />)
        )}
        {!!packs.data?.length && (
          <>
            <div className="section-title">
              <h2>
                <Package /> Installed from
              </h2>
            </div>
            {packs.data.map((p) => (
              <PackCard key={p.id} p={p} />
            ))}
          </>
        )}
      </div>
      {installing && <Install onClose={() => setInstalling(false)} />}
    </Page>
  );
}

function SkillCard({ s, pack }: { s: Skill; pack?: Pack }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState("");
  const body = useQuery({ queryKey: ["skill", s.name, file], queryFn: () => get<{ content: string }>(`/skills/${enc(s.name)}${file ? `?file=${enc(file)}` : ""}`), enabled: open });
  const rated = s.ups + s.downs;
  return (
    <div className="card stack">
      <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
        <button className="icon sm" onClick={() => setOpen(!open)} aria-label={open ? "Hide" : "Show"}>
          {open ? <ChevronDown /> : <ChevronRight />}
        </button>
        <div className="grow">
          <div className="row" style={{ gap: 6 }}>
            <b className="mono">{s.name}</b>
            <span className="pill">{s.origin === "pack" ? "Installed" : s.builtIn ? "Built in" : "Learned"}</span>
            {s.hasScripts && <span className="pill">Scripts</span>}
            {s.hasServer && <span className="pill ok">Tools</span>}
          </div>
          <div className="small">{s.description}</div>
          <div className="muted small">
            {s.uses ? `Used ${s.uses} time${s.uses === 1 ? "" : "s"}` : "Not used yet"}
            {rated ? ` · ${s.ups} 👍 ${s.downs} 👎` : ""}
            {s.versions > 1 ? ` · ${s.versions} versions` : ""}
            {pack ? ` · from ${pack.name}` : ""}
          </div>
        </div>
      </div>
      {open && (
        <>
          {!!s.files.length && (
            <div className="row" style={{ gap: 6 }}>
              {["", ...s.files].map((f) => (
                <button key={f || "SKILL.md"} className={`btn sm ${file === f ? "dark" : "ghost"}`} onClick={() => setFile(f)}>
                  {f || "SKILL.md"}
                </button>
              ))}
            </div>
          )}
          {body.data ? <pre className="code-block">{body.data.content}</pre> : <Loading error={body.error} />}
          {s.origin === "learned" && (
            <div className="row end">
              <Act className="btn sm danger" confirm={`Remove ${s.name}? Its versions${s.hasServer ? " and its tools" : ""} go with it.`} onClick={() => del(`/skills/${enc(s.name)}`).then(refresh)}>
                Remove
              </Act>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function PackCard({ p }: { p: Pack }) {
  return (
    <div className="card stack">
      <div>
        <b>{p.name}</b>
        <div className="muted small">
          {p.skills.length} skill{p.skills.length === 1 ? "" : "s"}: {p.skills.map((s) => s.name).join(", ")} · updated {ago(p.updatedAt)}
          {p.commit ? ` · ${p.commit.slice(0, 7)}` : ""}
        </div>
        {!!p.replaced.length && <div className="muted small">Replaced by your team's own version: {p.replaced.join(", ")}</div>}
      </div>
      {!!p.servers.length && <Servers servers={p.servers} />}
      <div className="row">
        <Act className="btn sm" onClick={() => post(`/packs/${enc(p.id)}/update`).then(refresh).then(() => toast("Up to date"))}>
          <RotateCw /> Update
        </Act>
        <Act className="btn sm danger" confirm={`Remove ${p.name} and its skills?`} onClick={() => del(`/packs/${enc(p.id)}`).then(refresh)}>
          Remove
        </Act>
      </div>
    </div>
  );
}

function Servers({ servers }: { servers: PackServer[] }) {
  return (
    <div className="card tint stack">
      <span className="small">It also mentions these tool servers. Add the ones you want in Settings → Connections:</span>
      {servers.map((s) => (
        <div key={s.name} className="small">
          <b className="mono">{s.name}</b> <span className="mono muted">{s.url ?? s.command}</span>
          {s.note && <div className="muted">{s.note}</div>}
        </div>
      ))}
    </div>
  );
}

function Install({ onClose }: { onClose: () => void }) {
  const [url, setUrl] = useState("");
  const [found, setFound] = useState<Preview | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const look = async () => {
    const p = await post<Preview>("/packs/preview", { url: url.trim() });
    setFound(p);
    setPicked(new Set(p.skills.length <= 12 ? p.skills.map((s) => s.name) : []));
  };
  const toggle = (name: string) => {
    const next = new Set(picked);
    if (next.has(name)) next.delete(name);
    else next.add(name);
    setPicked(next);
  };
  return (
    <Modal title="Install skills" onClose={onClose}>
      <div className="stack">
        <Field label="GitHub repository" hint="Any repository with skill folders (a folder with a SKILL.md). A link to one folder installs just that one.">
          <input
            className="input mono"
            value={url}
            onChange={(e) => {
              setUrl(e.target.value);
              setFound(null);
            }}
            placeholder="https://github.com/anthropics/skills"
          />
        </Field>
        {!found ? (
          <div className="row end">
            <button className="btn" onClick={onClose}>
              Cancel
            </button>
            <Act className="btn primary" disabled={!url.trim()} onClick={look}>
              Look inside
            </Act>
          </div>
        ) : (
          <>
            <div className="muted small">
              {found.name}: {found.skills.length} skill{found.skills.length === 1 ? "" : "s"}. Your bots will read what you install, so pick what you trust and need.
            </div>
            <div className="stack" style={{ maxHeight: "40vh", overflow: "auto" }}>
              {found.skills.map((s) => (
                <label key={s.name} className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap", gap: 8 }}>
                  <input type="checkbox" checked={picked.has(s.name)} onChange={() => toggle(s.name)} />
                  <span>
                    <b className="mono">{s.name}</b>
                    <div className="muted small">{s.description}</div>
                  </span>
                </label>
              ))}
            </div>
            {!!found.servers.length && <Servers servers={found.servers} />}
            <div className="row end">
              <button className="btn" onClick={onClose}>
                Cancel
              </button>
              <Act
                className="btn primary"
                disabled={!picked.size}
                onClick={async () => {
                  const r = await post<{ pack: Pack; skipped: string[] }>("/packs", { url: found.url, skills: [...picked] });
                  toast(`Installed ${r.pack.skills.length} skill${r.pack.skills.length === 1 ? "" : "s"}${r.skipped.length ? ` (${r.skipped.join(", ")} already installed)` : ""}`);
                  await refresh();
                  onClose();
                }}
              >
                Install {picked.size || ""}
              </Act>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

function Practice() {
  const q = useQuery({ queryKey: ["improve"], queryFn: () => get<Improve>("/improve") });
  const chats = useChats();
  const [chat, setChat] = useState("");
  if (!q.data) return null;
  const set = (p: Partial<Improve>) => put<Improve>("/improve", p).then(() => q.refetch());
  const target = chat || chats.data?.[0]?.id || "";
  return (
    <>
      <div className="section-title">
        <h2>
          <Dumbbell /> Getting better
        </h2>
      </div>
      <div className="card stack">
        <span className="small">
          Bots write down what they learn as they work. Overnight, each team that did something can also look back over the day (what you corrected, what failed, which skills helped) and improve its skills, tools and notes.
        </span>
        <Seg
          value={q.data.mode}
          onChange={(mode) => void set({ mode })}
          options={[
            { value: "practice", label: "Practice session" },
            { value: "coach", label: "Quick review" },
            { value: "off", label: "Off" },
          ]}
        />
        {q.data.mode === "practice" && (
          <Field label="Most a session may spend (USD)" hint="A session runs on the team's machine like any background task and counts toward your spending limits. Nights with nothing to learn from are skipped.">
            <input className="input" type="number" min={0.1} max={20} step={0.1} defaultValue={q.data.budgetUsd} onBlur={(e) => Number(e.target.value) > 0 && Number(e.target.value) !== q.data!.budgetUsd && void set({ budgetUsd: Number(e.target.value) })} />
          </Field>
        )}
        <label className="row" style={{ flexWrap: "nowrap", gap: 8, alignItems: "flex-start" }}>
          <input type="checkbox" className="switch" checked={q.data.autoSkills} onChange={(e) => void set({ autoSkills: e.target.checked })} />
          <span className="small">
            Let bots change what a skill says without asking me.
            <div className="muted">Off: changes to skills wait for you in Learning. A bot with its own Skills setting keeps it. Every change can be undone, and a version that does worse is put back.</div>
          </span>
        </label>
        <label className="row" style={{ flexWrap: "nowrap", gap: 8, alignItems: "flex-start" }}>
          <input type="checkbox" className="switch" checked={q.data.autoTools} onChange={(e) => void set({ autoTools: e.target.checked })} />
          <span className="small">
            Also let them publish scripts and tools without asking me.
            <div className="muted">Off: anything with code in it waits for you first. Published code runs on every team's machine.</div>
          </span>
        </label>
        {!!chats.data?.length && (
          <div className="row">
            {chats.data.length > 1 && (
              <select className="input" style={{ width: "auto" }} value={target} onChange={(e) => setChat(e.target.value)}>
                {chats.data.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>
            )}
            <Act
              className="btn sm"
              onClick={async () => {
                const r = await post<{ runId?: string; skipped?: string }>(`/chats/${enc(target)}/practice`);
                toast(r.runId ? "Practice session started. Its report will show up in the chat." : `Not started: ${r.skipped}`);
              }}
            >
              <Dumbbell /> Practice now
            </Act>
          </div>
        )}
      </div>
    </>
  );
}

function Problems() {
  const q = useQuery({ queryKey: ["problems"], queryFn: () => get<Problem[]>("/problems?status=open") });
  const chats = useChats();
  if (!q.data?.length) return null;
  return (
    <>
      <div className="section-title">
        <h2>
          <TriangleAlert /> Problems bots ran into
        </h2>
      </div>
      {q.data.map((p) => (
        <div key={p.id} className="card stack">
          <div>
            <b>{p.what}</b>
            <div className="muted small">
              {p.bot ?? "A bot"}
              {p.chat_id ? ` in ${chats.data?.find((c) => c.id === p.chat_id)?.title ?? "a chat"}` : ""} · {ago(p.created_at)}
            </div>
          </div>
          {p.details && <pre className="code-block">{p.details}</pre>}
          <div className="row end">
            <Act className="btn sm" onClick={() => post(`/problems/${enc(p.id)}`, { status: "dismissed" }).then(() => q.refetch())}>
              Done
            </Act>
          </div>
        </div>
      ))}
    </>
  );
}
