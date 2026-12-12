// The Office area of Forge's web app (plan R4.3): routes under /app/office/..., built as its own chunk.
// It signs in with the Desk Identity, not Forge's operator token, and talks only to /office/api/... on this
// origin. Its language and direction are scoped to its own root element: switching to Persian or Arabic
// mirrors the Office area and nothing else on the page.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Bot, FileSpreadsheet, FolderOpen, GitPullRequest, Inbox, LogOut, ScrollText, Search, SearchCheck, ShieldCheck, SlidersHorizontal, Wrench } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, Redirect, Route, Switch, useLocation } from "wouter";
import { Empty, Loading, Page } from "../ui/kit.tsx";
import type { DeskMembership, Me } from "./contract.gen.ts";
import { LanguageSwitch } from "./components/LanguageSwitch.tsx";
import { FeedbackProvider, FeedbackSlot, isSyntheticDesk, SyntheticBanner, type FeedbackRenderer } from "./components/slots.tsx";
import { Text } from "./components/text.tsx";
import { dirOf, initialLang, LangContext, storedLang, storeLang, useT, type Lang } from "./i18n/index.tsx";
import { ChangePassword } from "./screens/ChangePassword.tsx";
import { SignIn } from "./screens/SignIn.tsx";
import { hasOperatorHint } from "./operator.ts";
import { SessionProvider, useMe, useSession } from "./session.tsx";
import "./office.css";

/** The desk-scoped screens, in navigation order. Each has its own strings file (i18n/<screen>.<lang>.json). */
export const DESK_SCREENS = ["decisions", "changes", "workbooks", "library", "findings", "activity", "staff", "settings"] as const;
export type DeskScreen = (typeof DESK_SCREENS)[number];

const ICONS: Record<DeskScreen | "admin", ReactNode> = {
  decisions: <Inbox />,
  changes: <GitPullRequest />,
  workbooks: <FileSpreadsheet />,
  library: <FolderOpen />,
  findings: <SearchCheck />,
  activity: <ScrollText />,
  staff: <Bot />,
  settings: <SlidersHorizontal />,
  admin: <ShieldCheck />,
};

const DESK_STORE = "forge.office.desk";
const lastDesk = () => {
  try {
    return localStorage.getItem(DESK_STORE);
  } catch {
    return null;
  }
};
const rememberDesk = (id: string) => {
  try {
    localStorage.setItem(DESK_STORE, id);
  } catch {
    /* private mode */
  }
};

const officeQc = new QueryClient({ defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: true } } });

export interface OfficeAppProps {
  /** FB1's feedback button, rendered in every screen's bar. */
  feedback?: FeedbackRenderer;
  /** For tests: a fresh query cache. */
  queryClient?: QueryClient;
}

export function OfficeApp({ feedback, queryClient }: OfficeAppProps = {}) {
  const [lang, setLangState] = useState<Lang>(initialLang);
  const setLang = useCallback((l: Lang) => {
    storeLang(l);
    setLangState(l);
  }, []);
  // A person's language comes from their account unless they picked one on this device.
  const onSignedIn = useCallback((me: Me) => {
    if (!storedLang()) setLangState(me.language);
  }, []);
  const langState = useMemo(() => ({ lang, setLang }), [lang, setLang]);
  return (
    <LangContext.Provider value={langState}>
      <div className="office" data-office-root="" dir={dirOf(lang)} lang={lang}>
        <QueryClientProvider client={queryClient ?? officeQc}>
          <FeedbackProvider value={feedback ?? null}>
            <SessionProvider onSignedIn={onSignedIn}>
              <Gate />
            </SessionProvider>
          </FeedbackProvider>
        </QueryClientProvider>
      </div>
    </LangContext.Provider>
  );
}

function Gate() {
  const { status, refresh } = useSession();
  const t = useT("shell");
  if (status.kind === "loading") return <Loading />;
  if (status.kind === "error")
    return (
      <Empty icon={<Wrench />} title={t("loadFailed")} action={<button className="btn" onClick={() => void refresh()}>{t("retry")}</button>}>
        <bdi dir="auto">{status.error.message}</bdi>
      </Empty>
    );
  if (status.kind === "out") return <SignIn ended={status.ended} />;
  if (status.me.password_change_required) return <ChangePassword />;
  return <Shell />;
}

function Shell() {
  const me = useMe();
  return (
    <div className="o-app">
      <Switch>
        <Route path="/d/:desk/:screen">{(p) => <DeskArea deskId={p.desk} screen={p.screen} />}</Route>
        <Route path="/d/:desk">{(p) => <Redirect to={`/d/${encodeURIComponent(p.desk)}/decisions`} replace />}</Route>
        <Route path="/admin">
          <Frame desk={null} screen="admin">
            {me.is_admin ? <Placeholder screen="admin" deskId={null} /> : <NotFound />}
          </Frame>
        </Route>
        <Route path="/">
          <Home />
        </Route>
        <Route>
          <Frame desk={null} screen="">
            <NotFound />
          </Frame>
        </Route>
      </Switch>
    </div>
  );
}

/** /app/office: the last desk used on this device, else the first; a person on no desk sees why. */
function Home() {
  const me = useMe();
  const t = useT("shell");
  const remembered = lastDesk();
  const desk = me.desks.find((d) => d.desk_id === remembered) ?? me.desks[0];
  if (desk) return <Redirect to={`/d/${encodeURIComponent(desk.desk_id)}/decisions`} replace />;
  return (
    <Frame desk={null} screen="">
      <Empty icon={<Inbox />} title={t("desk.none")}>
        {t("desk.noneHint")}
      </Empty>
    </Frame>
  );
}

function DeskArea({ deskId, screen }: { deskId: string; screen: string }) {
  const me = useMe();
  const desk = me.desks.find((d) => d.desk_id === deskId);
  useEffect(() => {
    if (desk) rememberDesk(desk.desk_id);
  }, [desk]);
  // Like the API: a desk you are not on is simply not there (404, never 403).
  if (!desk || !(DESK_SCREENS as readonly string[]).includes(screen))
    return (
      <Frame desk={desk ?? null} screen="">
        <NotFound />
      </Frame>
    );
  return (
    <Frame desk={desk} screen={screen}>
      <Placeholder screen={screen as DeskScreen} deskId={desk.desk_id} />
    </Frame>
  );
}

/** The rail and the main area around one screen; the synthetic-data banner tops every screen of a demo desk. */
function Frame({ desk, screen, children }: { desk: DeskMembership | null; screen: string; children: ReactNode }) {
  return (
    <>
      <Rail desk={desk} screen={screen} />
      <main className="o-main" id="office-main">
        {desk && isSyntheticDesk(desk) && <SyntheticBanner />}
        {children}
      </main>
    </>
  );
}

function Rail({ desk, screen }: { desk: DeskMembership | null; screen: string }) {
  const me = useMe();
  const { logout } = useSession();
  const t = useT("shell");
  const [, navigate] = useLocation();
  const current = desk ?? me.desks.find((d) => d.desk_id === lastDesk()) ?? me.desks[0] ?? null;
  const operator = hasOperatorHint();
  const name = me.user.display_name || me.username || me.user.id;
  return (
    <aside className="o-rail">
      <div className="o-rail-head">
        <span className="o-brand">{t("brand")}</span>
        {operator && (
          // A full page load into Forge's own shell, which checks the operator token itself.
          <a href="/app/" className="btn ghost sm o-forge-link">
            Forge
          </a>
        )}
      </div>
      {me.desks.length > 0 && (
        <label className="o-desk-pick">
          <span className="muted small">{t("desk.label")}</span>
          <select
            className="input"
            dir="auto"
            value={current?.desk_id ?? ""}
            onChange={(e) => navigate(`/d/${encodeURIComponent(e.target.value)}/${(DESK_SCREENS as readonly string[]).includes(screen) ? screen : "decisions"}`)}
          >
            {me.desks.map((d) => (
              <option key={d.desk_id} value={d.desk_id} dir="auto">
                {d.desk_name}
              </option>
            ))}
          </select>
        </label>
      )}
      <nav className="o-nav" aria-label={t("nav.label")}>
        {current &&
          DESK_SCREENS.map((s) => (
            <Link key={s} href={`/d/${encodeURIComponent(current.desk_id)}/${s}`} className={screen === s ? "active" : ""} aria-current={screen === s ? "page" : undefined} data-nav={s}>
              {ICONS[s]}
              <span>{t(`nav.${s}`)}</span>
            </Link>
          ))}
        {me.is_admin && (
          <Link href="/admin" className={screen === "admin" ? "active" : ""} aria-current={screen === "admin" ? "page" : undefined} data-nav="admin">
            {ICONS.admin}
            <span>{t("nav.admin")}</span>
          </Link>
        )}
      </nav>
      <div className="o-rail-foot">
        <LanguageSwitch />
        <div className="o-user">
          <span className="muted small">{t("account")}</span>
          <Text className="o-user-name">{name}</Text>
          <button type="button" className="btn ghost sm" onClick={() => void logout()}>
            <LogOut /> {t("signout")}
          </button>
        </div>
      </div>
    </aside>
  );
}

/** A screen that a later package fills (FW1-FW5): its title, what it will hold, and the feedback slot. */
function Placeholder({ screen, deskId }: { screen: DeskScreen | "admin"; deskId: string | null }) {
  const t = useT(screen);
  const ts = useT("shell");
  return (
    <Page title={t("title")} actions={<FeedbackSlot screen={screen} deskId={deskId} />}>
      <Empty icon={ICONS[screen]} title={t("body")}>
        {ts("soon")}
      </Empty>
    </Page>
  );
}

function NotFound() {
  const t = useT("shell");
  return (
    <Empty icon={<Search />} title={t("notFound.title")} action={<Link href="/" className="btn">{t("notFound.back")}</Link>}>
      {t("notFound.body")}
    </Empty>
  );
}
