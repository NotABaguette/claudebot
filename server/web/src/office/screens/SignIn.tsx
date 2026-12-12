// Office sign-in: user name and password against the Desk Identity (POST /auth/login). The answer sets the
// session cookie; the body carries only who signed in. A wrong name, a wrong password and a disabled account all
// read the same (401); ten wrong tries from one address make it wait (429 with Retry-After).
import { useEffect, useState } from "react";
import { OfficeApiError } from "../api.ts";
import { LanguageSwitch } from "../components/LanguageSwitch.tsx";
import { LOCALES, useLang, useT } from "../i18n/index.tsx";
import { useSession } from "../session.tsx";

export function waitText(seconds: number, t: ReturnType<typeof useT>, locale: string): string {
  const fmt = (n: number) => new Intl.NumberFormat(locale).format(n);
  return seconds < 120 ? t("wait.seconds", { n: fmt(Math.max(1, seconds)) }) : t("wait.minutes", { n: fmt(Math.ceil(seconds / 60)) });
}

export function SignIn({ ended }: { ended?: boolean }) {
  const t = useT("signin");
  const ts = useT("shell");
  const { lang } = useLang();
  const { login } = useSession();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [until, setUntil] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (until == null) return;
    const id = setInterval(() => {
      const n = Date.now();
      setNow(n);
      if (n >= until) setUntil(null);
    }, 1000);
    return () => clearInterval(id);
  }, [until]);

  const waiting = until != null && until > now;
  const message = waiting ? t("err.rateLimited", { wait: waitText(Math.ceil((until - now) / 1000), t, LOCALES[lang]) }) : err;

  return (
    <div className="o-signin">
      <form
        className="card"
        aria-labelledby="o-signin-title"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!username.trim() || !password) return setErr(t("err.invalid"));
          setErr(null);
          setBusy(true);
          try {
            await login(username.trim(), password);
          } catch (x) {
            setPassword("");
            if (!(x instanceof OfficeApiError)) setErr(t("err.network"));
            else if (x.status === 401) setErr(t("err.failed"));
            else if (x.status === 429) {
              if (x.retryAfter != null && x.retryAfter > 0) {
                setNow(Date.now());
                setUntil(Date.now() + x.retryAfter * 1000);
                setErr(null);
              } else setErr(t("err.rateLimitedNoWait"));
            } else if (x.status === 400 || x.status === 422) setErr(t("err.invalid"));
            else setErr(t("err.server", { status: x.status }));
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="o-signin-top">
          <span className="o-brand">{ts("brand")}</span>
          <LanguageSwitch />
        </div>
        <h1 id="o-signin-title">{t("title")}</h1>
        <p className="muted small">{t("lead")}</p>
        {ended && !message && (
          <div className="o-msg" role="status">
            {ts("sessionEnded")}
          </div>
        )}
        <label className="field">
          <span>{t("username")}</span>
          <input className="input" name="username" autoComplete="username" dir="auto" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
        </label>
        <label className="field">
          <span>{t("password")}</span>
          <input className="input" type="password" name="password" autoComplete="current-password" dir="auto" value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {message && (
          <div className="o-msg err" role="alert" data-error={waiting ? "rate_limited" : undefined}>
            {message}
          </div>
        )}
        <button className="btn primary lg" type="submit" disabled={busy || waiting}>
          {busy ? <span className="spinner" aria-label={ts("loading")} /> : t("submit")}
        </button>
      </form>
    </div>
  );
}
