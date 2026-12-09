import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, Route, Router, Switch, useLocation } from "wouter";
import { UNAUTHORIZED, get, post } from "./api.ts";
import { botMap, qc, useBots, useChats, useGlobalEvents, usePendingApprovals, useUnread } from "./queries.ts";
import { Activity, ChatRuns, RunView } from "./screens/Activity.tsx";
import { Automations, Goals } from "./screens/Automations.tsx";
import { ChatScreen } from "./screens/Chat.tsx";
import { Library, LearningScreen, Machine, More, Settings } from "./screens/More.tsx";
import { BotEditor, BotList, ChatList, ChatRows, TeamEditor } from "./screens/Teams.tsx";
import { Act, Loading, Toaster } from "./ui/kit.tsx";

type Auth = "checking" | "in" | "out";

export function App() {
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
  useKeyboardViewport();
  return (
    <QueryClientProvider client={qc}>
      <Router base="/app">
        {auth === "checking" ? <Loading /> : auth === "out" ? <Login onIn={() => (qc.clear(), setAuth("in"))} /> : <Shell onLogout={() => (qc.clear(), setAuth("out"))} />}
      </Router>
      <Toaster />
    </QueryClientProvider>
  );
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

function Login({ onIn }: { onIn: () => void }) {
  const [token, setToken] = useState("");
  const [err, setErr] = useState("");
  return (
    <div className="login">
      <form
        className="card stack"
        onSubmit={async (e) => {
          e.preventDefault();
          setErr("");
          try {
            await post("/auth/session", { token: token.trim() });
            onIn();
          } catch (x) {
            setErr((x as Error).message);
          }
        }}
      >
        <div style={{ fontSize: 40, textAlign: "center" }}>🔥</div>
        <h1 style={{ textAlign: "center" }}>Forge</h1>
        <p className="muted small" style={{ margin: 0, textAlign: "center" }}>
          Sign in with your server's app token (it's in <code>/etc/forge/forge.env</code> as APP_TOKEN).
        </p>
        <input className="input mono" type="password" autoComplete="current-password" name="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="App token" autoFocus />
        {err && <div className="err small">{err}</div>}
        <button className="btn primary" disabled={!token.trim()}>
          Sign in
        </button>
        <input type="text" name="username" autoComplete="username" value="forge" readOnly hidden />
      </form>
    </div>
  );
}

function Shell({ onLogout }: { onLogout: () => void }) {
  useGlobalEvents();
  const [loc] = useLocation();
  const approvals = usePendingApprovals();
  const pending = approvals.data?.length ?? 0;
  const inChat = /^\/chats\/[^/]+$/.test(loc);
  const tabs = [
    { href: "/", ico: "💬", label: "Chats", on: loc === "/" || loc.startsWith("/chats") || loc === "/new" },
    { href: "/activity", ico: "⚡️", label: "Activity", on: loc.startsWith("/activity") || loc.startsWith("/runs"), badge: pending },
    { href: "/more", ico: "☰", label: "More", on: ["/more", "/bots", "/learning", "/settings"].some((p) => loc.startsWith(p)) },
  ];
  return (
    <div className={`app${inChat ? "" : " with-tabs"}`}>
      <Sidebar pending={pending} />
      <main className="main">
        <Switch>
          <Route path="/" component={ChatList} />
          <Route path="/new">{() => <TeamEditor />}</Route>
          <Route path="/chats/:id/settings">{(p) => <TeamEditor id={p.id} />}</Route>
          <Route path="/chats/:id/runs">{(p) => <ChatRuns id={p.id} />}</Route>
          <Route path="/chats/:id/goals">{(p) => <Goals chatId={p.id} />}</Route>
          <Route path="/chats/:id/automations">{(p) => <Automations chatId={p.id} />}</Route>
          <Route path="/chats/:id/library">{(p) => <Library chatId={p.id} />}</Route>
          <Route path="/chats/:id/library/:title">{(p) => <Library chatId={p.id} title={decodeURIComponent(p.title)} />}</Route>
          <Route path="/chats/:id/machine">{(p) => <Machine chatId={p.id} />}</Route>
          <Route path="/chats/:id">{(p) => <ChatScreen key={p.id} id={p.id} />}</Route>
          <Route path="/runs/:id">{(p) => <RunView key={p.id} id={p.id} />}</Route>
          <Route path="/activity" component={Activity} />
          <Route path="/more" component={More} />
          <Route path="/bots" component={BotList} />
          <Route path="/bots/new">{() => <BotEditor />}</Route>
          <Route path="/bots/:id">{(p) => <BotEditor id={p.id} />}</Route>
          <Route path="/learning" component={LearningScreen} />
          <Route path="/settings">{() => <Settings onLogout={onLogout} />}</Route>
          <Route>
            <div className="empty">
              Not found. <Link href="/">Back to chats</Link>
            </div>
          </Route>
        </Switch>
      </main>
      {!inChat && (
        <nav className="tabs" aria-label="Sections">
          {tabs.map((t) => (
            <Link key={t.href} href={t.href} className={t.on ? "active" : ""}>
              <span className="ico">{t.ico}</span>
              {t.label}
              {!!t.badge && <span className="badge">{t.badge}</span>}
            </Link>
          ))}
        </nav>
      )}
    </div>
  );
}

function Sidebar({ pending }: { pending: number }) {
  const chats = useChats();
  const bots = useBots();
  const unread = useUnread();
  const [loc] = useLocation();
  const cls = (p: string) => (loc === p || (p !== "/" && loc.startsWith(p)) ? "active" : "");
  return (
    <aside className="sidebar">
      <div className="row" style={{ padding: "14px 14px 6px" }}>
        <b className="grow" style={{ fontSize: 17 }}>
          🔥 Forge
        </b>
        <Link href="/new" className="btn small primary">
          + New
        </Link>
      </div>
      <nav className="nav">
        <Link href="/activity" className={cls("/activity")}>
          ⚡️ <span className="grow">Activity</span>
          {!!pending && <span className="badge">{pending}</span>}
        </Link>
        <Link href="/bots" className={cls("/bots")}>
          🤖 Bots
        </Link>
        <Link href="/learning" className={cls("/learning")}>
          🧠 Learning
        </Link>
        <Link href="/settings" className={cls("/settings")}>
          ⚙️ Settings
        </Link>
        <div className="sep" />
        {chats.data ? <ChatRows chats={chats.data} map={botMap(bots.data)} unread={unread} compact /> : <Loading error={chats.error} />}
        {chats.data && !chats.data.length && (
          <Act className="btn small" onClick={() => chats.refetch()}>
            Refresh
          </Act>
        )}
      </nav>
    </aside>
  );
}
