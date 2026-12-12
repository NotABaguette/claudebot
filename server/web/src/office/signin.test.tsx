// Office sign-in against POST /auth/login: success, the error states the contract defines (401, 429 with
// Retry-After) and the rest, and the forced password change.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App.tsx";
import { byText, click, deskApi, errors, example, type FakeServer, go, meExample, render, submit, type, unmount, waitFor } from "./test/harness.tsx";

let server: FakeServer;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem("forge.office.lang", "en");
});

afterEach(async () => {
  for (const url of server.urls()) expect(url).toMatch(/^\/office\/api\/v1\//);
  await unmount();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** Not signed in yet: GET /me answers 401, and the login answer is set per test. */
async function signInPage(login: Parameters<FakeServer["on"]>[1]) {
  server = deskApi(null).install();
  server.on("POST /office/api/v1/auth/login", login);
  go("/app/office/d/dsk_purchasing/changes");
  await render(<App />);
  await waitFor(() => document.querySelector('input[name="username"]'));
}

async function signIn(user = "s.ahmadi", password = "رمز عبور خیلی امن") {
  await type(document.querySelector('input[name="username"]'), user);
  await type(document.querySelector('input[name="password"]'), password);
  await submit(document.querySelector("form"));
}

const alertText = () => document.querySelector('[role="alert"]')?.textContent ?? "";
const button = () => document.querySelector<HTMLButtonElement>('button[type="submit"]')!;

describe("Office sign-in", () => {
  it("signs in with the contract's example and lands where the person was going", async () => {
    const me = meExample({ language: "en" });
    await signInPage({ body: { ...example<object>("identity", "LoginResult.signed_in"), me } });
    await signIn();
    await waitFor(() => document.querySelector('nav a[data-nav="changes"][aria-current="page"]'));
    expect(location.pathname).toBe("/app/office/d/dsk_purchasing/changes");
    const login = server.calls.find((c) => c.url === "/office/api/v1/auth/login")!;
    expect(login.method).toBe("POST");
    expect(login.headers["x-forge-csrf"]).toBe("1");
    expect(login.headers["content-type"]).toBe("application/json");
    expect(login.body).toEqual({ username: "s.ahmadi", password: "رمز عبور خیلی امن" });
  });

  it("follows the account's language after sign-in when none was picked on this device", async () => {
    localStorage.removeItem("forge.office.lang");
    server = deskApi(meExample({ language: "fa" })).install();
    server.on("GET /office/api/v1/me", errors.notSignedIn());
    go("/app/office");
    await render(<App />);
    await waitFor(() => document.querySelector('input[name="username"]'));
    await signIn();
    await waitFor(() => document.querySelector<HTMLElement>("[data-office-root]")!.dir === "rtl");
    expect(document.querySelector("h1")!.textContent).toBe("تصمیم‌ها");
  });

  it("401: one message for an unknown user, a wrong password or a disabled account; the password is cleared", async () => {
    await signInPage(errors.authFailed());
    await signIn();
    await waitFor(() => alertText());
    expect(alertText()).toBe("Wrong user name or password.");
    expect(document.querySelector<HTMLInputElement>('input[name="password"]')!.value).toBe("");
    expect(document.querySelector<HTMLInputElement>('input[name="username"]')!.value).toBe("s.ahmadi");
    // A failed sign-in is not a lost session: no "session ended" notice.
    expect(byText("Your session ended")).toHaveLength(0);
  });

  it("429 with Retry-After in seconds: says how long to wait and blocks the button until then", async () => {
    await signInPage(errors.rateLimited("90"));
    await signIn();
    await waitFor(() => alertText().includes("seconds"));
    expect(alertText()).toBe("Too many failed attempts. Try again in 90 seconds.");
    expect(button().disabled).toBe(true);
    expect(document.querySelector('[data-error="rate_limited"]')).not.toBeNull();
  });

  it("429 with Retry-After as an HTTP date, in Persian digits for a Persian reader", async () => {
    localStorage.setItem("forge.office.lang", "fa");
    const at = new Date(Date.now() + 10 * 60_000).toUTCString();
    await signInPage(errors.rateLimited(at));
    await signIn();
    await waitFor(() => alertText().includes("دقیقه"));
    expect(alertText()).toMatch(/[۹۱۰]+ دقیقه/);
    expect(button().disabled).toBe(true);
  });

  it("429 without Retry-After: asks to wait a few minutes, button stays usable", async () => {
    await signInPage(errors.rateLimited());
    await signIn();
    await waitFor(() => alertText());
    expect(alertText()).toBe("Too many failed attempts. Wait a few minutes and try again.");
    expect(button().disabled).toBe(false);
  });

  it("unblocks after the wait runs out", async () => {
    await signInPage(errors.rateLimited("1"));
    await signIn();
    await waitFor(() => button().disabled);
    await waitFor(() => !button().disabled, 4000);
    expect(alertText()).toBe("");
  });

  it("other failures: a server error with its status, an unreachable server, an empty form", async () => {
    await signInPage({ status: 502, body: { code: "bad_gateway", message: "Desk API down" } });
    await signIn();
    await waitFor(() => alertText());
    expect(alertText()).toBe("The server could not sign you in (error 502). Try again shortly.");

    server.on("POST /office/api/v1/auth/login", () => {
      throw new TypeError("Failed to fetch");
    });
    await signIn();
    await waitFor(() => alertText().startsWith("Could not reach"));

    const calls = server.calls.length;
    await type(document.querySelector('input[name="username"]'), "");
    await submit(document.querySelector("form"));
    expect(alertText()).toBe("Enter your user name and password.");
    expect(server.calls.length).toBe(calls);
  });

  it("forces a password change before anything else, then opens the shell", async () => {
    let changed = false;
    server = deskApi(meExample({ language: "en" })).install();
    server.on("GET /office/api/v1/me", () => ({ body: meExample({ language: "en", password_change_required: !changed }) }));
    server.on("POST /office/api/v1/auth/password", (req) => {
      if ((req.body as { current_password: string }).current_password !== "old password 1") return { status: 422, body: { code: "authentication_failed", message: "wrong", reasons: [{ code: "authentication_failed", message: "wrong" }] } };
      changed = true;
      return { status: 204 };
    });
    go("/app/office");
    await render(<App />);
    await waitFor(() => byText("Choose a new password").length);
    expect(document.querySelector("nav")).toBeNull();
    const [cur, next, again] = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="password"]'));
    await type(cur, "bad");
    await type(next, "short");
    await type(again, "short");
    await submit(document.querySelector("form"));
    expect(alertText()).toBe("Use at least 12 characters.");
    await type(next, "a long new password");
    await submit(document.querySelector("form"));
    expect(alertText()).toBe("The two new passwords are different.");
    await type(again, "a long new password");
    await submit(document.querySelector("form"));
    await waitFor(() => alertText() === "The current password is wrong.");
    await type(cur, "old password 1");
    await submit(document.querySelector("form"));
    await waitFor(() => document.querySelector("nav a[data-nav]"));
    const write = server.calls.filter((c) => c.url === "/office/api/v1/auth/password").at(-1)!;
    expect(write.headers["x-forge-csrf"]).toBe("1");
    expect(write.body).toEqual({ current_password: "old password 1", new_password: "a long new password" });
  });

  it("signs out from the password screen too", async () => {
    server = deskApi(meExample({ language: "en", password_change_required: true })).install();
    go("/app/office");
    await render(<App />);
    await waitFor(() => byText("Choose a new password").length);
    await click(Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "Sign out"));
    await waitFor(() => byText("Sign in to Forge Office").length);
  });
});
