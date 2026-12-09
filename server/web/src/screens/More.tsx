import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { del, enc, get, post, put } from "../api.ts";
import { botMap, qc, useBots, useChats } from "../queries.ts";
import type { Health, Learning, SpendView } from "../types.ts";
import { Act, Field, Loading, Modal, Page, Seg, StatusPill, ago, toast, usd } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";

export function More() {
  const chats = useChats();
  return (
    <Page title="More">
      <div className="list">
        <Link href="/bots" className="item">
          <span className="emoji">🤖</span>
          <span className="grow">Bots</span>
        </Link>
        <Link href="/learning" className="item">
          <span className="emoji">🧠</span>
          <span className="grow">Learning</span>
        </Link>
        <Link href="/settings" className="item">
          <span className="emoji">⚙️</span>
          <span className="grow">Settings</span>
        </Link>
      </div>
      <h3>Per chat</h3>
      <div className="list">
        {chats.data?.map((c) => (
          <Link key={c.id} href={`/chats/${c.id}/automations`} className="item">
            <span className="grow">{c.title}</span>
            <span className="muted small">automations ›</span>
          </Link>
        ))}
      </div>
    </Page>
  );
}

// ---------- library ----------
export function Library({ chatId, title }: { chatId: string; title?: string }) {
  const list = useQuery({ queryKey: ["pages", chatId], queryFn: () => get<{ title: string; updated_at: string }[]>(`/chats/${enc(chatId)}/pages`) });
  const page = useQuery({ queryKey: ["page", chatId, title], queryFn: () => get<{ title: string; markdown: string }>(`/chats/${enc(chatId)}/pages/${enc(title!)}`), enabled: !!title });
  if (title)
    return (
      <Page title={`📄 ${title}`} back={`/chats/${chatId}/library`} actions={page.data && <button className="btn small" onClick={() => navigator.clipboard?.writeText(page.data.markdown).then(() => toast("Copied"))}>Copy</button>}>
        {page.isLoading || page.error ? <Loading error={page.error} /> : <div className="card"><Markdown text={page.data!.markdown} /></div>}
      </Page>
    );
  return (
    <Page title="Library" back={`/chats/${chatId}`}>
      {list.isLoading ? (
        <Loading error={list.error} />
      ) : !list.data?.length ? (
        <div className="empty">Pages the bots save (plans, notes, drafts) appear here.</div>
      ) : (
        <div className="list">
          {list.data.map((p) => (
            <Link key={p.title} href={`/chats/${chatId}/library/${enc(p.title)}`} className="item">
              <span className="emoji">📄</span>
              <span className="grow">{p.title}</span>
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
  const source: Record<string, string> = { coach: "from a conversation", edit: "from your edit", outcome: "from a run's result", dream: "overnight review", feedback: "from your rating", bot: "the bot proposed it" };
  return (
    <Page title="Learning" back="/more" actions={<Seg value={filter} onChange={setFilter} options={[{ value: "pending", label: "Waiting" }, { value: "all", label: "All" }]} />}>
      {q.isLoading ? (
        <Loading error={q.error} />
      ) : !q.data?.length ? (
        <div className="empty">{filter === "pending" ? "Nothing waiting for review." : "Nothing learned yet."}</div>
      ) : (
        <div className="stack">
          {q.data.map((l) => (
            <div key={l.id} className="card stack">
              <div className="row">
                <span>{l.kind === "skill" ? "📘" : "🧠"}</span>
                <b className="grow mono small">{l.path}</b>
                <StatusPill status={l.status} />
              </div>
              <div className="muted small">
                {l.bot_id ? `${map.get(l.bot_id)?.name ?? "A bot"} · ` : ""}
                {source[l.source] ?? l.source} · {ago(l.created_at)}
                {l.action === "delete" && " · removes this"}
              </div>
              {l.reason && <div className="small">{l.reason}</div>}
              {open === l.id && l.content && <pre className="card mono small" style={{ whiteSpace: "pre-wrap", margin: 0 }}>{l.content}</pre>}
              <div className="row">
                {l.content && (
                  <button className="btn small ghost" onClick={() => setOpen(open === l.id ? null : l.id)}>
                    {open === l.id ? "Hide" : "Show"}
                  </button>
                )}
                <span className="grow" />
                {l.status === "pending" && (
                  <>
                    <Act className="btn small danger" onClick={() => act(l.id, "reject")}>
                      Reject
                    </Act>
                    <Act className="btn small primary" onClick={() => act(l.id, "approve")}>
                      Approve
                    </Act>
                  </>
                )}
                {l.status === "applied" && (
                  <>
                    <Act className="btn small" onClick={() => act(l.id, "undo")}>
                      Undo
                    </Act>
                    <Act className="btn small danger" confirm="Forget this for good?" onClick={() => act(l.id, "forget")}>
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
      narrow={false}
      actions={<Seg value={tab} onChange={setTab} options={[{ value: "terminal", label: "Terminal" }, { value: "files", label: "Files" }]} />}
    >
      <div className="stack" style={{ height: "100%" }}>
        <div className="row">
          <span className="muted small">Preview a dev server:</span>
          <input className="input" style={{ width: 90 }} value={port} onChange={(e) => setPort(e.target.value)} inputMode="numeric" aria-label="Port" />
          <Act
            className="btn small"
            onClick={async () => {
              const { url } = await post<{ url: string }>(`/chats/${enc(chatId)}/machine/preview`, { port: Number(port) });
              window.open(url, "_blank", "noopener,noreferrer");
            }}
          >
            Open preview
          </Act>
          <span className="grow" />
          <Act className="btn small danger" confirm="Restart the machine? Running programs stop; files in /workspace stay." onClick={() => post(`/chats/${enc(chatId)}/machine/reset`).then(() => toast("Restarted"))}>
            Restart
          </Act>
        </div>
        {tab === "terminal" ? <Terminal chatId={chatId} /> : <Files chatId={chatId} />}
      </div>
    </Page>
  );
}

function Terminal({ chatId }: { chatId: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [state, setState] = useState("connecting…");
  useEffect(() => {
    let ws: WebSocket | undefined;
    let disposed = false;
    let cleanup = () => {};
    void (async () => {
      const [{ Terminal: XTerm }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit"), import("@xterm/xterm/css/xterm.css")]);
      if (disposed || !box.current) return;
      const term = new XTerm({ fontSize: 13, cursorBlink: true, theme: { background: "#0b0d10" }, fontFamily: "ui-monospace, Menlo, Consolas, monospace" });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.open(box.current);
      fit.fit();
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/chats/${enc(chatId)}/machine/terminal?cols=${term.cols}&rows=${term.rows}`);
      ws.binaryType = "arraybuffer";
      const dec = new TextDecoder();
      ws.onopen = () => setState("");
      ws.onclose = (e) => setState(e.reason ? `closed: ${e.reason}` : "disconnected");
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
      <div ref={box} className="term" style={{ height: "60dvh" }} />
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
          <button className="btn small" onClick={() => setPath(up)}>
            ‹ Up
          </button>
        )}
        {path}
      </div>
      {q.isLoading || q.error ? (
        <Loading error={q.error} />
      ) : (
        <div className="list">
          {q.data!.entries.length === 0 && <div className="empty">Empty folder</div>}
          {q.data!.entries.map((e) => (
            <button key={e.name} className="item" onClick={() => (e.type === "dir" ? setPath(`${path}/${e.name}`.replace("//", "/")) : open(`${path}/${e.name}`).catch((x) => toast(`⚠️ ${x.message}`)))}>
              <span className="emoji">{e.type === "dir" ? "📁" : "📄"}</span>
              <span className="grow mono small">{e.name}</span>
              {e.type === "file" && e.size !== undefined && <span className="muted small">{e.size < 1024 ? `${e.size} B` : `${Math.round(e.size / 1024)} KB`}</span>}
            </button>
          ))}
        </div>
      )}
      {file && (
        <Modal title={file.path.split("/").pop()} onClose={() => setFile(null)}>
          <pre className="mono small" style={{ whiteSpace: "pre-wrap", margin: 0 }}>{file.content}</pre>
        </Modal>
      )}
    </div>
  );
}

// ---------- settings ----------
export function Settings({ onLogout }: { onLogout: () => void }) {
  const health = useQuery({ queryKey: ["health"], queryFn: () => get<Health>("/health") });
  return (
    <Page title="Settings" back="/more">
      {health.isLoading || !health.data ? <Loading error={health.error} /> : <Safety h={health.data} refresh={() => health.refetch()} />}
      <Provider />
      <Telegram />
      <Sessions onLogout={onLogout} />
      <h2>Audit log</h2>
      <a className="btn" href="/audit?format=csv" download>
        ⬇️ Export CSV
      </a>
    </Page>
  );
}

function Safety({ h, refresh }: { h: Health; refresh: () => void }) {
  const s: SpendView = h.spend;
  const [limits, setLimits] = useState({ dailyUsd: String(s.limits.dailyUsd), hourlyUsd: String(s.limits.hourlyUsd), maxConcurrentRuns: String(s.limits.maxConcurrentRuns) });
  const pct = (a: number, b: number) => `${Math.min(100, b ? (a / b) * 100 : 0)}%`;
  return (
    <>
      <h2>🛡 Safety</h2>
      <div className="card stack">
        {h.halted && <div className="err">⏹ Everything is stopped. Schedules, heartbeats and triggers are paused.</div>}
        {s.blocked && <div className="err">Spend cap reached: {String(s.blocked)}</div>}
        <div className="small">
          Today {usd(s.dayUsd)} of {usd(s.limits.dailyUsd)}
        </div>
        <div className="meter">
          <div style={{ width: pct(s.dayUsd, s.limits.dailyUsd) }} />
        </div>
        <div className="small">
          This hour {usd(s.hourUsd)} of {usd(s.limits.hourlyUsd)}
        </div>
        <div className="meter">
          <div style={{ width: pct(s.hourUsd, s.limits.hourlyUsd) }} />
        </div>
        {s.subscriptionDayUsd > 0 && <div className="muted small">Subscription use today (not counted): {usd(s.subscriptionDayUsd)}</div>}
        <div className="row">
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
              ▶️ Resume everything
            </Act>
          ) : (
            <Act className="btn danger solid" confirm="Stop every run and loop, empty the queue and pause all schedules?" onClick={() => post("/control/stop-all").then(refresh)}>
              ⏹ Stop everything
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
      <h2>🧩 Model provider</h2>
      <div className="card stack">
        <div className="small">
          {p.kind === "anthropic" ? "Anthropic" : "OpenAI-compatible"} · <span className="mono">{p.baseUrl}</span> · {p.hasKey ? <span className="ok">key saved</span> : <span className="err">no key</span>}
        </div>
        <div className="muted small">
          Fast {p.models.fast || "default"} · Build {p.models.build || "default"} · Deep {p.models.deep || "default"}
        </div>
        <div className="small">Claude subscription for team machines: {p.subscription ? <span className="ok">connected</span> : "not connected"}</div>
        <div className="row">
          <button className="btn small" onClick={() => setEdit(true)}>
            Change provider or key
          </button>
          <button className="btn small" onClick={() => setSub(true)}>
            {p.subscription ? "Replace" : "Add"} subscription token
          </button>
          {p.subscription && (
            <Act className="btn small danger" confirm="Remove the subscription token?" onClick={() => del("/settings/subscription").then(() => q.refetch())}>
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

function Telegram() {
  const q = useQuery({ queryKey: ["telegram"], queryFn: () => get<{ configured: boolean; bot: string | null; mode: string; paired: boolean; links: number }>("/settings/telegram") });
  const [token, setToken] = useState("");
  const [pair, setPair] = useState<{ code: string | null; link?: string } | null>(null);
  if (!q.data) return <Loading error={q.error} />;
  const t = q.data;
  return (
    <>
      <h2>✈️ Telegram</h2>
      <div className="card stack">
        {t.configured ? (
          <>
            <div className="small">
              @{t.bot} · {t.paired ? <span className="ok">paired</span> : <span className="err">not paired</span>} · {t.links} linked chat{t.links === 1 ? "" : "s"}
            </div>
            <div className="row">
              <Act className="btn small" confirm="Forget the paired Telegram account? You'll get a new pairing code." onClick={async () => setPair({ code: (await post<{ pairCode?: string; code?: string }>("/settings/telegram/unpair")).pairCode ?? null, link: `https://t.me/${t.bot}` })}>
                Pair again
              </Act>
              <Act className="btn small danger" confirm="Turn Telegram off?" onClick={() => del("/settings/telegram").then(() => q.refetch())}>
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
          <div className="card">
            Open <a href={pair.link} target="_blank" rel="noopener noreferrer">{pair.link}</a> and send:
            <pre className="mono">/start {pair.code}</pre>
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
      <h2>🔑 Signed-in browsers</h2>
      {q.data ? (
        <div className="list">
          {q.data.map((s) => (
            <div key={s.id} className="item">
              <span className="grow">
                <div className="small">{s.userAgent?.slice(0, 80) ?? "Unknown browser"}</div>
                <div className="sub">
                  {s.ip} · active {ago(s.lastSeen)} {s.current && "· this browser"}
                </div>
              </span>
              {!s.current && (
                <Act className="btn small danger" onClick={() => del(`/auth/sessions/${s.id}`).then(() => q.refetch())}>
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
