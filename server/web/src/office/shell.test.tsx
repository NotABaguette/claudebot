// The Office shell inside Forge's web app: reachable without an operator token, scoped direction, navigation,
// admin and demo-desk handling, and every request on the app's own origin.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App.tsx";
import { setOperatorHint } from "./operator.ts";
import { byText, click, deskApi, type FakeServer, go, meExample, render, unmount, waitFor } from "./test/harness.tsx";

let server: FakeServer;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.removeAttribute("dir");
  document.documentElement.setAttribute("lang", "en");
});

afterEach(async () => {
  // Every request of every test stayed on the app's origin, under the Office API (never Forge's operator API).
  for (const url of server?.urls() ?? []) {
    expect(new URL(url, location.origin).origin).toBe(location.origin);
    expect(url).toMatch(/^\/office\/api\/v1\//);
  }
  await unmount();
  vi.unstubAllGlobals();
});

const root = () => document.querySelector<HTMLElement>("[data-office-root]");
const nav = () => Array.from(document.querySelectorAll<HTMLAnchorElement>("nav a[data-nav]")).map((a) => a.dataset.nav);
const langButton = (name: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('[role="radio"]')).find((b) => b.textContent === name);

describe("Office shell", () => {
  it("opens without an operator token: Forge's /auth/me is never asked and no operator screen is linked", async () => {
    server = deskApi(meExample({ language: "en" })).install();
    go("/app/office");
    await render(<App />);
    await waitFor(() => location.pathname === "/app/office/d/dsk_purchasing/decisions" && root()?.querySelector("h1"));
    expect(server.urls()).not.toContain("/auth/me");
    expect(server.urls()).toContain("/office/api/v1/me");
    // Links only within Office: no Chats, Teams, Automations, Settings or other operator screens.
    const hrefs = Array.from(document.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs.length).toBeGreaterThan(5);
    for (const h of hrefs) expect(h).toMatch(/^\/app\/office(\/|$)/);
    expect(document.querySelector(".rail, .tabs")).toBeNull();
    expect(byText("Forge").filter((e) => e.tagName === "A")).toHaveLength(0);
  });

  it("offers a way back to Forge only when Forge itself has an operator session open in this tab", async () => {
    setOperatorHint(true);
    server = deskApi(meExample({ language: "en" })).install();
    go("/app/office/d/dsk_purchasing/library");
    await render(<App />);
    const link = await waitFor(() => document.querySelector<HTMLAnchorElement>("a.o-forge-link"));
    expect(link.getAttribute("href")).toBe("/app/");
  });

  it("shows Forge's token sign-in, not its screens, at /app/ without an operator session, with a way to Office", async () => {
    server = deskApi(null).install();
    server.on("GET /auth/me", { status: 401, body: { error: "unauthorized" } });
    go("/app/");
    await render(<App />);
    await waitFor(() => byText("Sign in to Forge").length);
    expect(document.querySelector(".rail, .tabs, [data-office-root]")).toBeNull();
    const office = Array.from(document.querySelectorAll("a")).find((a) => a.textContent === "Sign in to Office");
    expect(office?.getAttribute("href")).toBe("/app/office");
    // This test asked Forge, not Office: the origin check in afterEach is about Office, so clear it.
    expect(server.urls()).toEqual(["/auth/me"]);
    server.calls.length = 0;
  });

  it("switches language and mirrors only the Office root, never the page around it", async () => {
    server = deskApi(meExample({ language: "fa" })).install();
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    await waitFor(() => root()?.dir === "rtl");
    expect(root()!.lang).toBe("fa");
    expect(root()!.querySelector("h1")!.textContent).toBe("تصمیم‌ها");
    expect(document.documentElement.getAttribute("dir")).toBeNull();
    expect(document.documentElement.lang).toBe("en");
    expect(document.getElementById("root")!.getAttribute("dir")).toBeNull();

    await click(langButton("English"));
    expect(root()!.dir).toBe("ltr");
    expect(root()!.lang).toBe("en");
    expect(root()!.querySelector("h1")!.textContent).toBe("Decisions");

    await click(langButton("العربية"));
    expect(root()!.dir).toBe("rtl");
    expect(root()!.querySelector("h1")!.textContent).toBe("القرارات");
    expect(document.documentElement.getAttribute("dir")).toBeNull();
    // The choice is kept on this device and wins over the account's language next time.
    expect(localStorage.getItem("forge.office.lang")).toBe("ar");
  });

  it("navigates the desk screens; Admin is listed and opens only for an instance admin", async () => {
    server = deskApi(meExample({ language: "en", is_admin: true })).install();
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    await waitFor(() => nav().length);
    expect(nav()).toEqual(["decisions", "changes", "workbooks", "library", "findings", "activity", "staff", "settings", "admin"]);
    await click(document.querySelector('a[data-nav="workbooks"]'));
    expect(location.pathname).toBe("/app/office/d/dsk_purchasing/workbooks");
    expect(root()!.querySelector("h1")!.textContent).toBe("Workbooks");
    await click(document.querySelector('a[data-nav="admin"]'));
    expect(location.pathname).toBe("/app/office/admin");
    expect(root()!.querySelector("h1")!.textContent).toBe("Admin");
  });

  it("hides Admin from a non-admin and refuses its address", async () => {
    server = deskApi(meExample({ language: "en", is_admin: false })).install();
    go("/app/office/admin");
    await render(<App />);
    await waitFor(() => byText("Nothing here").length);
    expect(nav()).not.toContain("admin");
    expect(nav()).toContain("decisions");
  });

  it("answers a desk the person is not on like the API does: not found", async () => {
    server = deskApi(meExample({ language: "en" })).install();
    go("/app/office/d/dsk_someone_else/decisions");
    await render(<App />);
    await waitFor(() => byText("Nothing here").length);
  });

  it("carries the synthetic-data banner on every screen of a demo desk, and only there", async () => {
    const me = meExample({
      language: "en",
      desks: [
        { desk_id: "dsk_purchasing", desk_name: "خرید", roles: ["owner"] },
        { desk_id: "dsk_demo", desk_name: "Demo (synthetic data)", roles: ["owner"] },
      ],
    });
    server = deskApi(me).install();
    go("/app/office/d/dsk_demo/decisions");
    await render(<App />);
    await waitFor(() => document.querySelector('[data-synthetic="true"]'));
    for (const s of ["changes", "library", "settings"]) {
      await click(document.querySelector(`a[data-nav="${s}"]`));
      expect(document.querySelector('[data-synthetic="true"]'), s).not.toBeNull();
    }
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    await waitFor(() => root()?.querySelector("h1"));
    expect(document.querySelector('[data-synthetic="true"]')).toBeNull();
  });

  it("renders a mixed-direction desk name and person isolated in a Persian layout", async () => {
    server = deskApi(meExample({ language: "fa" })).install();
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    const name = await waitFor(() => document.querySelector<HTMLElement>(".o-user-name"));
    expect(name.tagName).toBe("BDI");
    expect(name.getAttribute("dir")).toBe("auto");
    expect(name.textContent).toBe("سارا احمدی");
    expect(document.querySelector("select")!.getAttribute("dir")).toBe("auto");
  });

  it("sends the CSRF header on writes (sign out) and nothing secret anywhere", async () => {
    server = deskApi(meExample({ language: "en" })).install();
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    const out = await waitFor(() => Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.includes("Sign out")));
    await click(out);
    await waitFor(() => byText("Sign in to Forge Office").length);
    const logout = server.calls.find((c) => c.url === "/office/api/v1/auth/logout")!;
    expect(logout.method).toBe("POST");
    expect(logout.headers["x-forge-csrf"]).toBe("1");
    for (const c of server.calls) expect(Object.keys(c.headers)).not.toContain("authorization");
  });

  it("returns to sign-in, saying why, when the session ends under a signed-in person", async () => {
    server = deskApi(meExample({ language: "en" })).install();
    go("/app/office/d/dsk_purchasing/decisions");
    await render(<App />);
    await waitFor(() => nav().length);
    const { OFFICE_UNAUTHORIZED } = await import("./api.ts");
    await waitFor(() => (window.dispatchEvent(new Event(OFFICE_UNAUTHORIZED)), byText("Your session ended. Sign in again.").length));
  });
});
