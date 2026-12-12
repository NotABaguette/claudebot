// The forced password change (Me.password_change_required): nothing else opens until it is done.
import { useState } from "react";
import { OfficeApiError } from "../api.ts";
import { LanguageSwitch } from "../components/LanguageSwitch.tsx";
import { useT } from "../i18n/index.tsx";
import { useSession } from "../session.tsx";

const MIN = 12;

export function ChangePassword() {
  const t = useT("password");
  const ts = useT("shell");
  const { changePassword, logout, refresh } = useSession();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="o-signin">
      <form
        className="card"
        aria-labelledby="o-password-title"
        onSubmit={async (e) => {
          e.preventDefault();
          if ([...next].length < MIN) return setErr(t("err.short"));
          if (next !== again) return setErr(t("err.mismatch"));
          setErr(null);
          setBusy(true);
          try {
            await changePassword(current, next);
          } catch (x) {
            if (!(x instanceof OfficeApiError)) setErr(ts("loadFailed"));
            else if (x.has("authentication_failed")) setErr(t("err.current"));
            else if (x.has("password_policy")) setErr(t("err.short"));
            else if (x.status === 401) await refresh();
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
        <h1 id="o-password-title">{t("title")}</h1>
        <p className="muted small">{t("lead")}</p>
        <input type="text" name="username" autoComplete="username" hidden readOnly />
        <label className="field">
          <span>{t("current")}</span>
          <input className="input" type="password" autoComplete="current-password" dir="auto" value={current} onChange={(e) => setCurrent(e.target.value)} autoFocus />
        </label>
        <label className="field">
          <span>{t("new")}</span>
          <input className="input" type="password" autoComplete="new-password" dir="auto" value={next} onChange={(e) => setNext(e.target.value)} />
        </label>
        <label className="field">
          <span>{t("confirm")}</span>
          <input className="input" type="password" autoComplete="new-password" dir="auto" value={again} onChange={(e) => setAgain(e.target.value)} />
        </label>
        {err && (
          <div className="o-msg err" role="alert">
            {err}
          </div>
        )}
        <div className="row between">
          <button type="button" className="btn ghost" onClick={() => void logout()}>
            {ts("signout")}
          </button>
          <button className="btn primary" type="submit" disabled={busy || !current || !next || !again}>
            {busy ? <span className="spinner" aria-label={ts("loading")} /> : t("submit")}
          </button>
        </div>
      </form>
    </div>
  );
}
