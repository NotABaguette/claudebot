import { QueryClientProvider } from "@tanstack/react-query";
import { Activity as ActivityIcon, Bot as BotIcon, Brain, Briefcase, Building2, Hammer, LayoutGrid, MessagesSquare, Plus, Search, Settings as SettingsIcon, ShieldCheck, Sparkles } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import { Link, Route, Router, Switch, useLocation } from "wouter";
import { UNAUTHORIZED, get, post } from "./api.ts";
import { setOperatorHint } from "./office/operator.ts";
import { botMap, qc, useBots, useChats, useGlobalEvents, usePendingApprovals, useUnread } from "./queries.ts";
import { Activity, ChatRuns, RunView } from "./screens/Activity.tsx";
import { TaskView, Tasks } from "./screens/Tasks.tsx";
import { Automations, Goals } from "./screens/Automations.tsx";
import { Builder } from "./screens/Builder.tsx";
import { ChatScreen } from "./screens/Chat.tsx";
import { Library, LearningScreen, Machine, More, Settings } from "./screens/More.tsx";
import { Memory } from "./screens/Memory.tsx";
import { Integrity, IntegrityCase } from "./screens/Integrity.tsx";
import { EditorScreen } from "./screens/Editor.tsx";
import { SkillsScreen } from "./screens/Skills.tsx";
import { BotEditor, BotList, ChatList, ChatRows, TeamEditor } from "./screens/Teams.tsx";
import { HUES, Mark } from "./ui/Avatar.tsx";
import { Empty, Loading, Toaster, useWide } from "./ui/kit.tsx";

type Auth = "checking" | "in" | "out";

// The Office area (docs/office/PLAN.md R4.3): its own chunk and its own sign-in (the Desk Identity). It never
// uses the operator token, so a person without one reaches Office and nothing else.
const OfficeApp = lazy(() => import("./office/OfficeApp.tsx").then((m) => ({ default: m.OfficeApp })));

export function App() {
  useKeyboardViewport();
  return (
    <QueryClientProvider client={qc}>
      <Router base="/app">
        <Switch>
          <Route path="/office" nest>
            <Suspense fallback={<Loading />}>
              <OfficeApp />
            </Suspense>
          </Route>
          <Route>
            <Forge />
          </Route>
        </Switch>
      </Router>
      <Toaster />
    </QueryClientProvider>
  );
}

/** Forge's operator screens, behind the operator token. None of this runs under /app/office. */
function Forge() {
  const [auth, setAuth] = useState<Auth>("checking");
  useEffect(() => {
    get("/auth/me").then(
      () => setAuth("in"),
      () => setAuth("out"),
    );
    const out = () => setAuth("out");
    window.addEventListener(UNAUTHORIZED, out);
    return () => window.removeEventListener(UNAUTHORIZED, out);
  }, []);
  useEffect(() => {
    if (auth !== "checking") setOperatorHint(auth === "in");
  }, [auth]);
  return auth === "checking" ? <Loading /> : auth === "out" ? <Login onIn={() => (qc.clear(), setAuth("in"))} /> : <Shell onLogout={() => (qc.clear(), setAuth("out"))} />;
}

/** iOS keeps the layout viewport when the keyboard opens; size the app to what is actually visible. */
function useKeyboardViewport() {
  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    const on = () => {
      const h = vv.height;
      document.documentElement.style.setProperty("--vvh", `${h}px`);
      document.documentElement.classList.toggle("kb-open", window.innerHeight - h > 120);
      if (vv.offsetTop > 0) window.scrollTo(0, 0);
    };
    on();
    vv.addEventListener("resize", on);
    vv.addEventListener("scroll", on);
    return () => {
      vv.removeEventListener("resize", on);
      vv.removeEventListener("scroll", on);
    };
  }, []);
}

/** The sign-in art: a team of tiles lined up at the anvil, one of them glowing. */
function Scene() {
  const tiles = [0, 1, 2, 3, 4, 5, 6];
  return (
    <svg className="scene" viewBox="0 0 600 700" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <radialGradient id="glow" cx="50%" cy="62%" r="55%">
          <stop offset="0" stopColor="#ff6a33" stopOpacity=".55" />
          <stop offset=".45" stopColor="#ff6a33" stopOpacity=".12" />
          <stop offset="1" stopColor="#ff6a33" stopOpacity="0" />
        </radialGradient>
        <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r="1" fill="#f2eee8" opacity=".08" />
        </pattern>
      </defs>
      <rect width="600" height="700" fill="url(#dots)" />
      <rect width="600" height="700" fill="url(#glow)" />
      {tiles.map((i) => {
        const x = 300 + (i - 3) * 74 - 28;
        const y = 300 + Math.abs(i - 3) * 22;
        const hot = i === 3;
        return (
          <g key={i} style={{ animation: `float ${5 + (i % 3)}s ease-in-out ${i * 0.4}s infinite alternate` }}>
            <rect x={x} y={y} width="56" height="56" rx="16" fill={hot ? "#ff6a33" : HUES[(i * 3) % HUES.length]} opacity={hot ? 1 : 0.22 + (3 - Math.abs(i - 3)) * 0.12} />
            {hot && <path d={`M${x + 30} ${y + 12}c1 6 8 9 8 16a9 9 0 0 1-18 .5c0-3.4 1.6-6 3.6-8 .2 2.5 1.6 4.3 3.4 4.8-.9-5.2 1.1-10.2 3-13.3z`} fill="#fff" />}
          </g>
        );
      })}
      <path d="M150 420h300l-36 42h-84l20 56h-100l20-56h-84z" fill="#f2eee8" opacity=".07" />
    </svg>
  );
}

function Login({ onIn }: { onIn: () => void }) {
  const [token, setToken] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="login">
      <div className="art">
        <Scene />
        <h2>Your team of bots, always on.</h2>
        <p>Describe what you need. Forge lines up the right bots, gives them a machine and keeps them working while you're away.</p>
      </div>
      <div className="panel">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setErr("");
            setBusy(true);
            try {
              await post("/auth/session", { token: token.trim() });
              onIn();
            } catch (x) {
              setErr((x as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <Mark size={40} />
          <h1>Sign in to Forge</h1>
          <p className="muted small" style={{ margin: 0 }}>
            Use your server's app token. It's <code>APP_TOKEN</code> in <code>/etc/forge/forge.env</code>.
          </p>
          <label className="field">
            <span>App token</span>
            <input className="input mono" type="password" autoComplete="current-password" name="password" value={token} onChange={(e) => setToken(e.target.value)} autoFocus />
          </label>
          {err && <div className="err small">{err}</div>}
          <button className="btn primary lg" disabled={!token.trim() || busy}>
            {busy ? <span className="spinner" /> : "Sign in"}
          </button>
          <input type="text" name="username" autoComplete="username" value="forge" readOnly hidden />
          <p className="muted small" style={{ margin: 0 }}>
            Here to review and approve work? <Link href="/office">Sign in to Office</Link> with your user name.
          </p>
        </form>
      </div>
    </div>
  );
}

function Shell({ onLogout }: { onLogout: () => void }) {
  useGlobalEvents();
  const [loc] = useLocation();
  const wide = useWide();
  const approvals = usePendingApprovals();
  const pending = approvals.data?.length ?? 0;
  const inChat = /^\/chats\/[^/]+$/.test(loc);
  const tabs = [
    { href: "/", icon: <MessagesSquare />, label: "Chats", on: loc === "/" || loc.startsWith("/chats") || loc === "/new" },
    { href: "/build", icon: <Hammer />, label: "Build", on: loc.startsWith("/build") },
    { href: "/activity", icon: <ActivityIcon />, label: "Activity", on: loc.startsWith("/activity") || loc.startsWith("/runs"), badge: pending },
    { href: "/more", icon: <LayoutGrid />, label: "More", on: ["/more", "/bots", "/learning", "/skills", "/settings"].some((p) => loc.startsWith(p)) },
  ];
  return (
    <div className={`app${inChat ? "" : " with-tabs"}`}>
      <Rail pending={pending} />
      <main className="main">
        <Switch>
          <Route path="/">{() => (wide ? <Builder /> : <ChatList />)}</Route>
          <Route path="/build">{() => <Builder />}</Route>
          <Route path="/new">{() => <TeamEditor />}</Route>
          <Route path="/chats/:id/settings">{(p) => <TeamEditor id={p.id} />}</Route>
          <Route path="/chats/:id/runs">{(p) => <ChatRuns id={p.id} />}</Route>
          <Route path="/chats/:id/goals">{(p) => <Goals chatId={p.id} />}</Route>
          <Route path="/chats/:id/automations">{(p) => <Automations chatId={p.id} />}</Route>
          <Route path="/chats/:id/memory">{(p) => <Memory chatId={p.id} />}</Route>
          <Route path="/chats/:id/library">{(p) => <Library chatId={p.id} />}</Route>
          <Route path="/chats/:id/library/:title">{(p) => <Library chatId={p.id} title={decodeURIComponent(p.title)} />}</Route>
          <Route path="/chats/:id/machine">{(p) => <Machine chatId={p.id} />}</Route>
          <Route path="/chats/:id">{(p) => <ChatScreen key={p.id} id={p.id} />}</Route>
          <Route path="/runs/:id">{(p) => <RunView key={p.id} id={p.id} />}</Route>
          <Route path="/tasks" component={Tasks} />
          <Route path="/tasks/:id">{(p) => <TaskView key={p.id} id={p.id} />}</Route>
          <Route path="/editor" component={EditorScreen} />
          <Route path="/integrity" component={Integrity} />
          <Route path="/integrity/:id">{(p) => <IntegrityCase key={p.id} id={decodeURIComponent(p.id)} />}</Route>
          <Route path="/activity" component={Activity} />
          <Route path="/more" component={More} />
          <Route path="/bots" component={BotList} />
          <Route path="/bots/new">{() => <BotEditor />}</Route>
          <Route path="/bots/:id">{(p) => <BotEditor id={p.id} />}</Route>
          <Route path="/learning" component={LearningScreen} />
          <Route path="/skills" component={SkillsScreen} />
          <Route path="/settings">{() => <Settings onLogout={onLogout} />}</Route>
          <Route>
            <Empty icon={<Search />} title="Nothing here" action={<Link href="/" className="btn">Back to Forge</Link>}>
              This page doesn't exist, or it moved.
            </Empty>
          </Route>
        </Switch>
      </main>
      {!inChat && (
        <nav className="tabs" aria-label="Sections">
          {tabs.map((t) => (
            <Link key={t.href} href={t.href} className={t.on ? "active" : ""} aria-current={t.on ? "page" : undefined}>
              {t.icon}
              {t.label}
              {!!t.badge && <span className="count">{t.badge}</span>}
            </Link>
          ))}
        </nav>
      )}
    </div>
  );
}

function Rail({ pending }: { pending: number }) {
  const chats = useChats();
  const bots = useBots();
  const unread = useUnread();
  const [loc] = useLocation();
  const [q, setQ] = useState("");
  const map = botMap(bots.data);
  const cls = (p: string) => (loc.startsWith(p) ? "active" : "");
  const needle = q.trim().toLowerCase();
  const shown = (chats.data ?? []).filter((c) => !needle || c.title.toLowerCase().includes(needle) || c.botIds.some((b) => map.get(b)?.name.toLowerCase().includes(needle)));
  return (
    <aside className="rail">
      <Link href="/" className="brand" style={{ color: "inherit", textDecoration: "none" }}>
        <Mark />
        Forge
      </Link>
      <div className="rail-actions">
        <Link href="/build" className="btn primary">
          <Hammer /> Build a team
        </Link>
        <Link href="/new" className="btn" title="New chat with bots you pick" aria-label="New chat">
          <Plus />
        </Link>
      </div>
      {(chats.data?.length ?? 0) > 4 && (
        <div className="search">
          <Search />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a chat" aria-label="Find a chat" />
        </div>
      )}
      <div className="rail-scroll">
        {chats.data ? (
          <ChatRows chats={shown} map={map} unread={unread} compact />
        ) : (
          <Loading error={chats.error} />
        )}
        {chats.data && !chats.data.length && <p className="muted small" style={{ padding: "12px 10px" }}>Your chats show up here. Start by building a team.</p>}
        {chats.data && !!chats.data.length && !shown.length && <p className="muted small" style={{ padding: "12px 10px" }}>No chat matches “{q}”.</p>}
      </div>
      <nav className="rail-nav" aria-label="Sections">
        <Link href="/activity" className={cls("/activity") || cls("/runs")}>
          <ActivityIcon /> Activity
          {!!pending && <span className="count" title={`${pending} waiting for you`}>{pending}</span>}
        </Link>
        <Link href="/tasks" className={cls("/tasks")}>
          <Briefcase /> Tasks
        </Link>
        <Link href="/integrity" className={cls("/integrity")}>
          <ShieldCheck /> Integrity
        </Link>
        <Link href="/bots" className={cls("/bots")}>
          <BotIcon /> Bots
        </Link>
        <Link href="/learning" className={cls("/learning")}>
          <Brain /> Learning
        </Link>
        <Link href="/skills" className={cls("/skills")}>
          <Sparkles /> Skills
        </Link>
        <Link href="/office">
          <Building2 /> Office
        </Link>
        <Link href="/settings" className={cls("/settings")}>
          <SettingsIcon /> Settings
        </Link>
      </nav>
    </aside>
  );
}

