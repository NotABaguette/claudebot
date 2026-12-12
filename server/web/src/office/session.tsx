// The Office sign-in session: who is signed in (Me), sign in, sign out and the forced password change.
// The session itself is the HttpOnly cookie __Host-office_session; nothing here stores a secret. Forge's
// operator token plays no part: an Office session is a named person from the Desk Identity (plan R4.3).
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { call, OFFICE_UNAUTHORIZED, OfficeApiError } from "./api.ts";
import type { LoginResult, Me } from "./contract.gen.ts";

export type SessionStatus =
  | { kind: "loading" }
  | { kind: "out"; ended?: boolean }
  | { kind: "in"; me: Me }
  | { kind: "error"; error: Error };

export interface Session {
  status: SessionStatus;
  /** The signed-in person, when there is one. */
  me: Me | null;
  login: (username: string, password: string) => Promise<Me>;
  logout: () => Promise<void>;
  /** Throws OfficeApiError; a wrong current password is reason authentication_failed (and does not end the session). */
  changePassword: (current: string, next: string) => Promise<void>;
  refresh: () => Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}

/** The signed-in person; only for components rendered inside the signed-in shell. */
export function useMe(): Me {
  const { me } = useSession();
  if (!me) throw new Error("useMe without a signed-in session");
  return me;
}

export function SessionProvider({ children, onSignedIn }: { children: ReactNode; onSignedIn?: (me: Me) => void }) {
  const [status, setStatus] = useState<SessionStatus>({ kind: "loading" });
  const onIn = useRef(onSignedIn);
  onIn.current = onSignedIn;

  const signedIn = useCallback((me: Me) => {
    setStatus({ kind: "in", me });
    onIn.current?.(me);
  }, []);

  const refresh = useCallback(async () => {
    try {
      signedIn(await call<Me>("getMe", undefined, undefined, { quiet401: true }));
    } catch (e) {
      if (e instanceof OfficeApiError && e.status === 401) setStatus((s) => ({ kind: "out", ended: s.kind === "in" }));
      else setStatus({ kind: "error", error: e as Error });
    }
  }, [signedIn]);

  useEffect(() => {
    void refresh();
    const ended = () => setStatus((s) => (s.kind === "in" ? { kind: "out", ended: true } : s));
    window.addEventListener(OFFICE_UNAUTHORIZED, ended);
    return () => window.removeEventListener(OFFICE_UNAUTHORIZED, ended);
  }, [refresh]);

  const login = useCallback(
    async (username: string, password: string) => {
      const r = await call<LoginResult>("login", undefined, { username, password }, { quiet401: true });
      signedIn(r.me);
      return r.me;
    },
    [signedIn],
  );

  const logout = useCallback(async () => {
    try {
      await call("logout", undefined, undefined, { quiet401: true });
    } catch {
      /* signed out on this side either way; the cookie expires on its own */
    }
    setStatus({ kind: "out" });
  }, []);

  const changePassword = useCallback(
    async (current: string, next: string) => {
      await call("changePassword", undefined, { current_password: current, new_password: next }, { quiet401: true });
      await refresh();
    },
    [refresh],
  );

  const value = useMemo<Session>(() => ({ status, me: status.kind === "in" ? status.me : null, login, logout, changePassword, refresh }), [status, login, logout, changePassword, refresh]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
