import { useQuery } from "@tanstack/react-query";
import { Bot as BotIcon, Brain, Briefcase, ChevronLeft, ChevronRight, Copy, Download, ExternalLink, File, FileText, Folder, KeyRound, Library as LibraryIcon, Play, Plug, RotateCw, Send, Settings as SettingsIcon, Shield, ShieldCheck, Sparkles, Square, Timer } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { del, enc, get, post, put } from "../api.ts";
import { botMap, qc, useBots, useChats } from "../queries.ts";
import type { Health, Learning, SpendView } from "../types.ts";
import { Avatar } from "../ui/Avatar.tsx";
import { Act, Empty, Field, Loading, Modal, Page, Seg, StatusPill, ago, toast, toastError, usd } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";
import { ApprovalSettings } from "./Approvals.tsx";
import { Connections } from "./Connections.tsx";
import { ModelSettingsSection } from "./ModelSettings.tsx";
import { CustomModelsSection, RolePromptsSection } from "./CustomModels.tsx";
import { FileIndexSection, MemoryFactsSection } from "./MemorySettings.tsx";
import { EditorSettingsSection } from "./Editor.tsx";

export function More() {
  const chats = useChats();
  return (
    <Page title="More" heading={<div className="page-head"><h1>More</h1></div>}>
      <div className="list">
        <Link href="/tasks" className="item">
          <Briefcase />
          <span className="main-col">
            <span className="t">Tasks</span>
            <span className="s">Delegated office work: watch it, get the delivery, undo it</span>
          </span>
          <ChevronRight />
        </Link>
        <Link href="/integrity" className="item">
          <ShieldCheck />
          <span className="main-col">
            <span className="t">Integrity</span>
            <span className="s">Cross-check documents and Excel reports; approve cases</span>
          </span>
          <ChevronRight />
        </Link>
        <Link href="/bots" className="item">
          <BotIcon />
          <span className="main-col">
            <span className="t">Bots</span>
            <span className="s">Everyone on your teams</span>
          </span>
          <ChevronRight />
        </Link>
        <Link href="/learning" className="item">
          <Brain />
          <span className="main-col">
            <span className="t">Learning</span>
            <span className="s">Memories and skills your bots picked up</span>
          </span>
          <ChevronRight />
        </Link>
        <Link href="/skills" className="item">
          <Sparkles />
          <span className="main-col">
            <span className="t">Skills</span>
            <span className="s">What your bots know how to do, and how they get better at it</span>
          </span>
          <ChevronRight />
        </Link>
        <Link href="/settings" className="item">
          <SettingsIcon />
          <span className="main-col">
            <span className="t">Settings</span>
            <span className="s">Model, spending limits, Telegram, sign-in</span>
          </span>
          <ChevronRight />
        </Link>
      </div>
      {!!chats.data?.length && (
        <>
          <div className="section-title">
            <h2>
              <Timer /> Automations by chat
            </h2>
          </div>
          <div className="list">
            {chats.data.map((c) => (
              <Link key={c.id} href={`/chats/${c.id}/automations`} className="item">
                <span className="main-col">
                  <span className="t">{c.title}</span>
                </span>
                <ChevronRight />
              </Link>
            ))}
          </div>
        </>
      )}
    </Page>
  );
}

// ---------- library ----------
export function Library({ chatId, title }: { chatId: string; title?: string }) {
  const list = useQuery({ queryKey: ["pages", chatId], queryFn: () => get<{ title: string; updated_at: string }[]>(`/chats/${enc(chatId)}/pages`) });
  const page = useQuery({ queryKey: ["page", chatId, title], queryFn: () => get<{ title: string; markdown: string }>(`/chats/${enc(chatId)}/pages/${enc(title!)}`), enabled: !!title });
  if (title)
    return (
      <Page title={title} back={`/chats/${chatId}/library`} actions={page.data && <button className="btn sm" onClick={() => navigator.clipboard?.writeText(page.data.markdown).then(() => toast("Copied"))}><Copy /> Copy</button>}>
        {page.isLoading || page.error ? <Loading error={page.error} /> : <article className="doc"><Markdown text={page.data!.markdown} /></article>}
      </Page>
    );
  return (
    <Page title="Library" back={`/chats/${chatId}`}>
      {list.isLoading ? (
        <Loading error={list.error} />
      ) : !list.data?.length ? (
        <Empty icon={<LibraryIcon />} title="The library is empty">Plans, notes and drafts the bots save for this chat show up here.</Empty>
      ) : (
        <div className="list">
          {list.data.map((p) => (
            <Link key={p.title} href={`/chats/${chatId}/library/${enc(p.title)}`} className="item">
              <FileText />
              <span className="main-col">
                <span className="t">{p.title}</span>
              </span>
              <span className="muted small">{ago(p.updated_at)}</span>
            </Link>
          ))}
        </div>
      )}
    </Page>
  );
}

// ---------- learning ----------
export function LearningScreen() {
  const [filter, setFilter] = useState<"pending" | "all">("pending");
  const q = useQuery({ queryKey: ["learning", filter], queryFn: () => get<Learning[]>(`/learning${filter === "pending" ? "?status=pending" : ""}`) });
  const bots = useBots();
  const map = botMap(bots.data);
  const [open, setOpen] = useState<string | null>(null);
  const act = async (id: string, action: string) => {
    await post(`/learning/${enc(id)}/${action}`);
    await qc.invalidateQueries({ queryKey: ["learning"] });
  };
  const source: Record<string, string> = { coach: "from a conversation", edit: "from your edit", outcome: "from a run's result", dream: "overnight review", practice: "from a practice session", cloud: "written during a run", rollback: "put back: the newer version did worse", feedback: "from your rating", bot: "the bot proposed it" };
  // a skill can carry code: before you keep it, every file is there to read
  const folder = (l: Learning): [string, string][] => {
    if (!l.files_json) return [];
    try {
      return Object.entries(JSON.parse(l.files_json) as Record<string, string>).filter(([f]) => f !== "SKILL.md" && f !== "CHANGELOG.md");
    } catch {
      return [];
    }
  };
  const tools = (l: Learning): string[] => {
    try {
      return ((JSON.parse(l.meta_json ?? "{}") as { tools?: { name: string }[] }).tools ?? []).map((t) => t.name);
    } catch {
      return [];
    }
  };
  return (
    <Page
      title="Learning"
      back="/more"
      heading={
        <div className="page-head">
          <h1>Learning</h1>
          <Seg value={filter} onChange={setFilter} options={[{ value: "pending", label: "Waiting for you" }, { value: "all", label: "Everything" }]} />
        </div>
      }
    >
      {q.isLoading ? (
        <Loading error={q.error} />
      ) : !q.data?.length ? (
        <Empty icon={<Brain />} title={filter === "pending" ? "Nothing to review" : "Nothing learned yet"}>
          {filter === "pending" ? "When a bot wants to keep a memory or a new skill and asks first, it shows up here." : "Bots learn from conversations, your ratings and edits, and run results."}
        </Empty>
      ) : (
        <div className="stack">
          {q.data.map((l) => (
            <div key={l.id} className="card stack">
              <div className="row" style={{ flexWrap: "nowrap" }}>
                {l.bot_id && map.get(l.bot_id) ? <Avatar bot={map.get(l.bot_id)} size="sm" /> : <span className="ava sm">{l.kind === "skill" ? <Sparkles style={{ width: 15, height: 15 }} /> : <Brain style={{ width: 15, height: 15 }} />}</span>}
                <b className="grow mono" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{l.path}</b>
                <span className="pill">{l.kind === "skill" ? "Skill" : "Memory"}</span>
                <StatusPill status={l.status} />
              </div>
              <div className="muted small">
                {l.bot_id ? `${map.get(l.bot_id)?.name ?? "A bot"} · ` : ""}
                {source[l.source] ?? l.source} · {ago(l.created_at)}
                {l.action === "delete" && " · removes this"}
              </div>
              {l.reason && <div className="small">{l.reason}</div>}
              {!!l.files?.length && (
                <div className="muted small">
                  Comes with: <span className="mono">{l.files.join(", ")}</span>
                  {tools(l).length ? ` · adds the tool${tools(l).length === 1 ? "" : "s"} ${tools(l).join(", ")}` : ""}
                </div>
              )}
              {open === l.id && l.content && <pre className="code-block">{l.content}</pre>}
              {open === l.id &&
                folder(l).map(([name, text]) => (
                  <div key={name} className="stack" style={{ gap: 4 }}>
                    <b className="mono small">{name}</b>
                    <pre className="code-block">{text}</pre>
                  </div>
                ))}
              <div className="row">
                {l.content && (
                  <button className="btn sm ghost" onClick={() => setOpen(open === l.id ? null : l.id)}>
                    {open === l.id ? "Hide" : "Show"}
                  </button>
                )}
                <span className="grow" />
                {l.status === "pending" && (
                  <>
                    <Act className="btn sm" onClick={() => act(l.id, "reject")}>
                      Reject
                    </Act>
                    <Act className="btn sm dark" onClick={() => act(l.id, "approve")}>
                      Keep it
                    </Act>
                  </>
                )}
                {l.status === "applied" && (
                  <>
                    <Act className="btn sm" onClick={() => act(l.id, "undo")}>
                      Undo
                    </Act>
                    <Act className="btn sm danger" confirm="Forget this for good?" onClick={() => act(l.id, "forget")}>
                      Forget
                    </Act>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </Page>
  );
}

// ---------- machine ----------
export function Machine({ chatId }: { chatId: string }) {
  const [tab, setTab] = useState<"terminal" | "files">("terminal");
  const [port, setPort] = useState("3000");
  return (
    <Page
      title="Team machine"
      back={`/chats/${chatId}`}
      wide
      actions={<Seg value={tab} onChange={setTab} options={[{ value: "terminal", label: "Terminal" }, { value: "files", label: "Files" }]} />}
    >
      <div className="stack">
        <div className="row">
          <span className="muted small">Preview a dev server on port</span>
          <input className="input" style={{ width: 90 }} value={port} onChange={(e) => setPort(e.target.value)} inputMode="numeric" aria-label="Port" />
          <Act
            className="btn sm"
            onClick={async () => {
              const { url } = await post<{ url: string }>(`/chats/${enc(chatId)}/machine/preview`, { port: Number(port) });
              window.open(url, "_blank", "noopener,noreferrer");
            }}
          >
            <ExternalLink /> Open preview
          </Act>
          <span className="grow" />
          <Act className="btn sm danger" confirm="Restart the machine? Running programs stop; files in /workspace stay." onClick={() => post(`/chats/${enc(chatId)}/machine/reset`).then(() => toast("Restarted"))}>
            <RotateCw /> Restart
          </Act>
        </div>
        {tab === "terminal" ? <Terminal chatId={chatId} /> : <Files chatId={chatId} />}
      </div>
    </Page>
  );
}

function Terminal({ chatId }: { chatId: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [state, setState] = useState("Connecting");
  useEffect(() => {
    let ws: WebSocket | undefined;
    let disposed = false;
    let cleanup = () => {};
    void (async () => {
      const [{ Terminal: XTerm }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit"), import("@xterm/xterm/css/xterm.css")]);
      if (disposed || !box.current) return;
      const term = new XTerm({ fontSize: 13, cursorBlink: true, theme: { background: "#0e0d0c", foreground: "#f2eee8", cursor: "#ff6a33", selectionBackground: "#ff6a3355" }, fontFamily: '"JetBrains Mono Variable", ui-monospace, Menlo, Consolas, monospace' });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.open(box.current);
      fit.fit();
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/chats/${enc(chatId)}/machine/terminal?cols=${term.cols}&rows=${term.rows}`);
      ws.binaryType = "arraybuffer";
      const dec = new TextDecoder();
      ws.onopen = () => setState("");
      ws.onclose = (e) => setState(e.reason ? `Closed: ${e.reason}` : "Disconnected");
      ws.onmessage = (m) => {
        if (typeof m.data === "string") {
          try {
            const msg = JSON.parse(m.data) as { type: string; message?: string };
            if (msg.type === "error") setState(msg.message ?? "error");
          } catch {
            term.write(m.data);
          }
        } else term.write(dec.decode(m.data as ArrayBuffer, { stream: true }));
      };
      const sub = term.onData((d) => ws?.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ type: "input", data: d })));
      const ro = new ResizeObserver(() => {
        fit.fit();
        if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
      });
      ro.observe(box.current);
      term.focus();
      cleanup = () => {
        ro.disconnect();
        sub.dispose();
        term.dispose();
      };
    })().catch((e) => setState(String(e)));
    return () => {
      disposed = true;
      ws?.close();
      cleanup();
    };
  }, [chatId]);
  return (
    <>
      {state && <div className="muted small">{state}</div>}
      <div ref={box} className="term" />
    </>
  );
}

function Files({ chatId }: { chatId: string }) {
  const [path, setPath] = useState("/workspace");
  const [file, setFile] = useState<{ path: string; content: string } | null>(null);
  const q = useQuery({ queryKey: ["files", chatId, path], queryFn: () => post<{ entries: { name: string; type: string; size?: number }[] }>(`/chats/${enc(chatId)}/machine/files/list`, { path }) });
  const up = path.split("/").slice(0, -1).join("/") || "/";
  const open = async (p: string) => {
    const r = await post<{ content?: string; text?: string }>(`/chats/${enc(chatId)}/machine/files/read`, { path: p, limit: 2000 });
    setFile({ path: p, content: r.content ?? r.text ?? JSON.stringify(r, null, 2) });
  };
  return (
    <div className="stack">
      <div className="row mono small">
        {path !== "/workspace" && (
          <button className="btn sm" onClick={() => setPath(up)}>
            <ChevronLeft /> Up
          </button>
        )}
        {path}
      </div>
      {q.isLoading || q.error ? (
        <Loading error={q.error} />
      ) : (
        <div className="list">
          {q.data!.entries.length === 0 && <div className="empty">This folder is empty.</div>}
          {q.data!.entries.map((e) => (
            <button key={e.name} className="item" onClick={() => (e.type === "dir" ? setPath(`${path}/${e.name}`.replace("//", "/")) : open(`${path}/${e.name}`).catch(toastError))}>
              {e.type === "dir" ? <Folder /> : <File />}
              <span className="main-col mono">{e.name}</span>
              {e.type === "file" && e.size !== undefined && <span className="muted small">{e.size < 1024 ? `${e.size} B` : `${Math.round(e.size / 1024)} KB`}</span>}
            </button>
          ))}
        </div>
      )}
      {file && (
        <Modal title={file.path.split("/").pop()} onClose={() => setFile(null)}>
          <pre className="code-block">{file.content}</pre>
        </Modal>
      )}
    </div>
  );
}

// ---------- settings ----------
export function Settings({ onLogout }: { onLogout: () => void }) {
  const health = useQuery({ queryKey: ["health"], queryFn: () => get<Health>("/health") });
  return (
    <Page title="Settings" back="/more" heading={<div className="page-head"><h1>Settings</h1></div>}>
      {health.isLoading || !health.data ? <Loading error={health.error} /> : <Safety h={health.data} refresh={() => health.refetch()} />}
      <ApprovalSettings />
      <Provider />
      <ModelSettingsSection />
      <CustomModelsSection />
      <RolePromptsSection />
      <MemoryFactsSection />
      <FileIndexSection />
      <EditorSettingsSection />
      <Connections />
      <Telegram />
      <OfficeSettings />
      <Sessions onLogout={onLogout} />
      <div className="section-title">
        <h2>
          <Download /> Audit log
        </h2>
        <a className="btn sm" href="/audit?format=csv" download>
          Export CSV
        </a>
      </div>
      <p className="muted small" style={{ margin: 0 }}>Every command, file change, approval and settings change, with who did it and when.</p>
    </Page>
  );
}

function Safety({ h, refresh }: { h: Health; refresh: () => void }) {
  const s: SpendView = h.spend;
  const [limits, setLimits] = useState({ dailyUsd: String(s.limits.dailyUsd), hourlyUsd: String(s.limits.hourlyUsd), maxConcurrentRuns: String(s.limits.maxConcurrentRuns) });
  const pct = (a: number, b: number) => `${Math.min(100, b ? (a / b) * 100 : 0)}%`;
  return (
    <>
      <div className="section-title">
        <h2>
          <Shield /> Spending and safety
        </h2>
      </div>
      <div className="card stack">
        {h.halted && <div className="notice error" style={{ justifySelf: "start" }}>Everything is stopped. Schedules, heartbeats and triggers are paused.</div>}
        {s.blocked && <div className="notice error" style={{ justifySelf: "start" }}>Spend cap reached: {String(s.blocked)}</div>}
        <div className="small">
          Today {usd(s.dayUsd)} of {usd(s.limits.dailyUsd)}
        </div>
        <div className="meter hot">
          <div style={{ width: pct(s.dayUsd, s.limits.dailyUsd) }} />
        </div>
        <div className="small">
          This hour {usd(s.hourUsd)} of {usd(s.limits.hourlyUsd)}
        </div>
        <div className="meter hot">
          <div style={{ width: pct(s.hourUsd, s.limits.hourlyUsd) }} />
        </div>
        {s.subscriptionDayUsd > 0 && <div className="muted small">Work on your Claude plan today, not counted against the caps: about {usd(s.subscriptionDayUsd)}</div>}
        <div className="row" style={{ alignItems: "flex-end" }}>
          <Field label="Daily cap $">
            <input className="input" style={{ width: 90 }} type="number" value={limits.dailyUsd} onChange={(e) => setLimits({ ...limits, dailyUsd: e.target.value })} />
          </Field>
          <Field label="Hourly cap $">
            <input className="input" style={{ width: 90 }} type="number" value={limits.hourlyUsd} onChange={(e) => setLimits({ ...limits, hourlyUsd: e.target.value })} />
          </Field>
          <Field label="Runs at once">
            <input className="input" style={{ width: 90 }} type="number" value={limits.maxConcurrentRuns} onChange={(e) => setLimits({ ...limits, maxConcurrentRuns: e.target.value })} />
          </Field>
          <Act className="btn" onClick={() => put("/settings/limits", { dailyUsd: Number(limits.dailyUsd), hourlyUsd: Number(limits.hourlyUsd), maxConcurrentRuns: Number(limits.maxConcurrentRuns) }).then(() => (toast("Saved"), refresh()))}>
            Save
          </Act>
        </div>
        <div className="row">
          {h.halted ? (
            <Act className="btn primary" onClick={() => post("/control/resume").then(refresh)}>
              <Play /> Resume everything
            </Act>
          ) : (
            <Act className="btn solid-danger" confirm="Stop every run and loop, empty the queue and pause all schedules?" onClick={() => post("/control/stop-all").then(refresh)}>
              <Square style={{ fill: "currentColor" }} /> Stop everything
            </Act>
          )}
        </div>
      </div>
    </>
  );
}

function Provider() {
  const q = useQuery({ queryKey: ["provider"], queryFn: () => get<{ kind: "anthropic" | "openai"; baseUrl: string; models: Record<string, string>; hasKey: boolean; subscription: boolean }>("/settings/provider") });
  const [edit, setEdit] = useState(false);
  const [sub, setSub] = useState(false);
  if (!q.data) return <Loading error={q.error} />;
  const p = q.data;
  return (
    <>
      <div className="section-title">
        <h2>
          <Plug /> Model
        </h2>
      </div>
      <div className="card stack">
        <div className="small">
          {p.kind === "anthropic" ? "Anthropic" : "OpenAI-compatible"} · <span className="mono">{p.baseUrl}</span> · {p.hasKey ? <span className="pill ok">Key saved</span> : <span className="pill bad">No key</span>}
        </div>
        <div className="muted small">
          Fast {p.models.fast || "default"} · Build {p.models.build || "default"} · Deep {p.models.deep || "default"}
        </div>
        <PlanStatus subscription={p.subscription} hasKey={p.hasKey} />
        <WebSearchStatus />
        <div className="row">
          <button className="btn sm" onClick={() => setEdit(true)}>
            Change provider or key
          </button>
          <button className="btn sm" onClick={() => setSub(true)}>
            {p.subscription ? "Replace" : "Add"} subscription token
          </button>
          {p.subscription && (
            <Act className="btn sm danger" confirm="Remove the subscription token?" onClick={() => del("/settings/subscription").then(() => q.refetch())}>
              Remove
            </Act>
          )}
        </div>
      </div>
      {edit && <ProviderForm p={p} onClose={() => (setEdit(false), void q.refetch())} />}
      {sub && <SubscriptionForm onClose={() => (setSub(false), void q.refetch())} />}
    </>
  );
}

function ProviderForm({ p, onClose }: { p: { kind: "anthropic" | "openai"; baseUrl: string; models: Record<string, string> }; onClose: () => void }) {
  const [kind, setKind] = useState(p.kind);
  const [baseUrl, setBaseUrl] = useState(p.baseUrl);
  const [apiKey, setKey] = useState("");
  const [models, setModels] = useState({ fast: p.models.fast ?? "", build: p.models.build ?? "", deep: p.models.deep ?? "" });
  return (
    <Modal title="Model provider" onClose={onClose}>
      <form className="stack" onSubmit={(e) => e.preventDefault()} autoComplete="off">
        <Seg value={kind} onChange={(k) => (setKind(k), setBaseUrl(k === "anthropic" ? "https://api.anthropic.com" : ""))} options={[{ value: "anthropic", label: "Anthropic" }, { value: "openai", label: "OpenAI-compatible" }]} />
        <Field label="Endpoint">
          <input className="input mono" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.openai.com/v1" />
        </Field>
        <Field label="API key" hint="Sent once to your server, checked with a tiny test call, then kept only there. Leave empty to keep the saved key.">
          <input className="input mono" type="password" autoComplete="new-password" value={apiKey} onChange={(e) => setKey(e.target.value)} />
        </Field>
        {(["fast", "build", "deep"] as const).map((m) => (
          <Field key={m} label={`${m[0].toUpperCase()}${m.slice(1)} model`}>
            <input className="input mono" value={models[m]} onChange={(e) => setModels({ ...models, [m]: e.target.value })} placeholder={kind === "anthropic" ? "default" : "required"} />
          </Field>
        ))}
        <div className="row end">
          <Act
            className="btn primary"
            onClick={async () => {
              await put("/settings/provider", { kind, baseUrl, apiKey: apiKey || undefined, models });
              toast("Saved and tested");
              onClose();
            }}
          >
            Test & save
          </Act>
        </div>
      </form>
    </Modal>
  );
}

function SubscriptionForm({ onClose }: { onClose: () => void }) {
  const [token, setToken] = useState("");
  return (
    <Modal title="Claude subscription" onClose={onClose}>
      <div className="stack">
        <p className="muted small" style={{ margin: 0 }}>
          On your own computer run <code>claude setup-token</code> and paste the token here. Team machines then run Claude Code on your subscription.
        </p>
        <input className="input mono" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="sk-ant-oat01-…" />
        <div className="row end">
          <Act className="btn primary" disabled={!token.trim()} onClick={() => put("/settings/subscription", { token: token.trim() }).then(onClose)}>
            Save
          </Act>
        </div>
      </div>
    </Modal>
  );
}

interface OfficeStatus {
  deskUrl: string | null;
  nextcloud: { url: string; user: string; root: string; hasPassword: boolean; updatedAt: string } | null;
  connection: { id: string; status: string; tools: { name: string; mode: string }[] } | null;
}

/** Forge Office: the Nextcloud account the Desk uses (the app password is sealed on the server) and the teams' "office" connection. */
function OfficeSettings() {
  const q = useQuery({ queryKey: ["office-settings"], queryFn: () => get<OfficeStatus>("/settings/office") });
  const [f, setF] = useState({ url: "", user: "", root: "/", appPassword: "" });
  const [editing, setEditing] = useState(false);
  if (!q.data) return <Loading error={q.error} />;
  const o = q.data;
  const nc = o.nextcloud;
  const form = editing || !nc;
  return (
    <>
      <div className="section-title">
        <h2>
          <Folder /> Office (Nextcloud)
        </h2>
      </div>
      <div className="card stack">
        {!o.deskUrl && <div className="muted small">The Desk service is not set up on this server (FORGE_DESK_URL). Office tools appear after it is.</div>}
        {nc && !form && (
          <>
            <div className="small">
              {nc.user} @ <span className="mono">{nc.url}</span> · folder <span className="mono">{nc.root}</span> · app password saved
            </div>
            <div className="row">
              <button className="btn sm" onClick={() => (setF({ url: nc.url, user: nc.user, root: nc.root, appPassword: "" }), setEditing(true))}>
                Change
              </button>
              <Act className="btn sm danger" confirm="Remove the Nextcloud account? Office tools stop working until you add one." onClick={() => del("/settings/office/nextcloud").then(() => q.refetch())}>
                Remove
              </Act>
            </div>
          </>
        )}
        {form && (
          <>
            <div className="muted small">Use a Nextcloud app password (Nextcloud → Settings → Security → Devices &amp; sessions), never your login password. It is stored encrypted and never shown again.</div>
            <input className="input mono" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} placeholder="https://cloud.example.com" />
            <input className="input" value={f.user} onChange={(e) => setF({ ...f, user: e.target.value })} placeholder="Nextcloud user" autoComplete="off" />
            <input className="input mono" value={f.root} onChange={(e) => setF({ ...f, root: e.target.value })} placeholder="/AI Workspace" />
            <input className="input mono" type="password" autoComplete="off" value={f.appPassword} onChange={(e) => setF({ ...f, appPassword: e.target.value })} placeholder={nc ? "App password (leave empty to keep)" : "App password"} />
            <div className="row">
              <Act
                className="btn primary"
                disabled={!f.url.trim() || !f.user.trim() || (!nc && !f.appPassword.trim())}
                onClick={async () => {
                  await put("/settings/office/nextcloud", { url: f.url.trim(), user: f.user.trim(), root: f.root.trim() || "/", ...(f.appPassword.trim() ? { appPassword: f.appPassword.trim() } : {}) });
                  setF({ ...f, appPassword: "" });
                  setEditing(false);
                  await q.refetch();
                }}
              >
                Save
              </Act>
              {editing && (
                <button className="btn sm" onClick={() => setEditing(false)}>
                  Cancel
                </button>
              )}
            </div>
          </>
        )}
        {o.deskUrl && (
          <div className="row">
            <span className="small grow">
              {o.connection ? (
                <>
                  Teams have the <span className="mono">office</span> connection ({o.connection.tools.length} tools, {o.connection.status}). Set each tool to Allow, Ask or Off under Connections.
                </>
              ) : (
                "Give your teams the Office tools: list, read, edit, create and convert Nextcloud files. Editing tools ask you first."
              )}
            </span>
            <Act className="btn sm" onClick={() => post("/settings/office/connect", {}).then(() => (q.refetch(), qc.invalidateQueries({ queryKey: ["connections"] })))}>
              {o.connection ? "Reconnect" : "Connect teams"}
            </Act>
          </div>
        )}
      </div>
    </>
  );
}

function Telegram() {
  const q = useQuery({ queryKey: ["telegram"], queryFn: () => get<{ configured: boolean; bot: string | null; mode: string; paired: boolean; links: number }>("/settings/telegram") });
  const [token, setToken] = useState("");
  const [pair, setPair] = useState<{ code: string | null; link?: string } | null>(null);
  if (!q.data) return <Loading error={q.error} />;
  const t = q.data;
  return (
    <>
      <div className="section-title">
        <h2>
          <Send /> Telegram
        </h2>
      </div>
      <div className="card stack">
        {t.configured ? (
          <>
            <div className="small">
              @{t.bot} · {t.paired ? <span className="pill ok">Paired</span> : <span className="pill warn">Not paired</span>} · {t.links} linked chat{t.links === 1 ? "" : "s"}
            </div>
            <div className="row">
              <Act className="btn sm" confirm="Forget the paired Telegram account? You'll get a new pairing code." onClick={async () => setPair({ code: (await post<{ pairCode?: string; code?: string }>("/settings/telegram/unpair")).pairCode ?? null, link: `https://t.me/${t.bot}` })}>
                Pair again
              </Act>
              <Act className="btn sm danger" confirm="Turn Telegram off?" onClick={() => del("/settings/telegram").then(() => q.refetch())}>
                Turn off
              </Act>
            </div>
          </>
        ) : (
          <>
            <div className="muted small">Talk to your bots from Telegram. Create a bot with @BotFather and paste its token.</div>
            <div className="row">
              <input className="input mono grow" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="123456789:AA…" />
              <Act
                className="btn primary"
                disabled={!token.trim()}
                onClick={async () => {
                  const r = await put<{ pairCode: string | null; link: string }>("/settings/telegram", { token: token.trim() });
                  setToken("");
                  setPair({ code: r.pairCode, link: r.link });
                  await q.refetch();
                }}
              >
                Connect
              </Act>
            </div>
          </>
        )}
        {pair?.code && (
          <div className="card tint stack">
            <span>
              Open <a href={pair.link} target="_blank" rel="noopener noreferrer">{pair.link}</a> and send:
            </span>
            <pre className="code-block">/start {pair.code}</pre>
          </div>
        )}
      </div>
    </>
  );
}

function Sessions({ onLogout }: { onLogout: () => void }) {
  const q = useQuery({ queryKey: ["sessions"], queryFn: () => get<{ id: string; createdAt: string; lastSeen: string; userAgent: string | null; ip: string | null; current: boolean }[]>("/auth/sessions") });
  return (
    <>
      <div className="section-title">
        <h2>
          <KeyRound /> Signed-in browsers
        </h2>
      </div>
      {q.data ? (
        <div className="list">
          {q.data.map((s) => (
            <div key={s.id} className="item">
              <span className="main-col">
                <span className="t">{browserName(s.userAgent)} {s.current && <span className="pill ok">This browser</span>}</span>
                <span className="s">
                  {s.ip} · active {ago(s.lastSeen)}
                </span>
              </span>
              {!s.current && (
                <Act className="btn sm danger" onClick={() => del(`/auth/sessions/${s.id}`).then(() => q.refetch())}>
                  Sign out
                </Act>
              )}
            </div>
          ))}
        </div>
      ) : (
        <Loading error={q.error} />
      )}
      <div className="row" style={{ marginTop: 10 }}>
        <Act className="btn danger" onClick={async () => (await post("/auth/logout"), onLogout())}>
          Sign out of this browser
        </Act>
      </div>
    </>
  );
}

function browserName(ua: string | null): string {
  if (!ua) return "Unknown browser";
  const os = /iPhone|iPad/.test(ua) ? "iPhone" : /Android/.test(ua) ? "Android" : /Mac OS X/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  const br = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  return os ? `${br} on ${os}` : br;
}

/** Background work runs on the Claude plan first and moves to the API key only when the plan's usage runs out. */
/** The server's own web search (SearXNG + Crawl4AI): what bots use to search and read the web. */
function WebSearchStatus() {
  const q = useQuery({ queryKey: ["websearch"], queryFn: () => get<{ search: boolean; reader: boolean; firewall: boolean | null }>("/settings/websearch"), retry: false, staleTime: 30_000 });
  const w = q.data;
  const pill = (ok: boolean | undefined, on: string, off: string) => (w ? <span className={`pill ${ok ? "ok" : "bad"}`}>{ok ? on : off}</span> : <span className="pill">Checking</span>);
  return (
    <div className="small stack" style={{ gap: 6 }}>
      <span className="row" style={{ gap: 6, flexWrap: "wrap" }}>
        Web search: {pill(w?.search, "Search up", "Search down")} {pill(w?.reader, "Page reader up", "Page reader down")}
        {w?.firewall === false && <span className="pill warn">Crawler firewall missing</span>}
      </span>
      <span className="muted">Bots search with your own SearXNG and read pages with Crawl4AI, on this server: no per-search fees.{w && !w.reader ? " Without the page reader, pages are read with a plain download (no JavaScript)." : ""}</span>
    </div>
  );
}

function PlanStatus({ subscription, hasKey }: { subscription: boolean; hasKey: boolean }) {
  const q = useQuery({ queryKey: ["plan"], queryFn: () => get<{ subscription: boolean; hasKey: boolean; limitedUntil: string | null; using: "plan" | "api" | "none" }>("/settings/plan"), enabled: subscription, retry: false });
  if (!subscription) return <div className="small">Claude plan: <span className="muted">not connected.</span> {hasKey ? "Background runs use the API key." : ""}</div>;
  const until = q.data?.limitedUntil;
  return (
    <div className="small stack" style={{ gap: 6 }}>
      <span className="row" style={{ gap: 6 }}>
        Claude plan: <span className="pill ok">Connected</span>
        {until && <span className="pill warn">Out of usage until {new Date(until).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}</span>}
        {until && (
          <Act className="btn sm ghost" onClick={() => del("/settings/plan/limit").then(() => q.refetch())}>
            Try the plan again
          </Act>
        )}
      </span>
      <span className="muted">
        Background runs, loops and schedules use your plan first.{" "}
        {hasKey ? (until ? "Until it resets they run on the API key." : "If the plan's usage runs out, they carry on with the API key until it resets.") : "Add an API key to keep working when the plan's usage runs out."} Chat replies and the team builder always use the API key.
      </span>
    </div>
  );
}
