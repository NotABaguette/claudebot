// Test harness for the Office area: a fake Desk API whose answers are the contract's own examples
// (office/contracts/examples), a fetch spy that records every request, and a tiny renderer on react-dom.
/// <reference types="node" />
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { vi } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const EXAMPLES = resolve(process.env.OFFICE_CONTRACTS ?? resolve(process.cwd(), "../office/contracts"), "examples");

/** A valid example document from office/contracts/examples/<area>/valid/<name>.json. */
export function example<T = unknown>(area: string, name: string): T {
  return JSON.parse(readFileSync(resolve(EXAMPLES, area, "valid", `${name}.json`), "utf8")) as T;
}

export interface Recorded {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
}

export interface Reply {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
  /** Raw body (a stream, for the live-stream tests). */
  raw?: BodyInit;
}

/** Handler for "METHOD /path" (the path as the browser sends it, query included), or a fallback for any request. */
export type Handler = (req: Recorded) => Reply | Promise<Reply>;

export class FakeServer {
  readonly calls: Recorded[] = [];
  readonly routes = new Map<string, Handler>();
  constructor(routes: Record<string, Handler | Reply> = {}) {
    for (const [k, v] of Object.entries(routes)) this.on(k, v);
  }
  on(key: string, h: Handler | Reply) {
    this.routes.set(key, typeof h === "function" ? h : () => h);
    return this;
  }
  readonly fetch = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const method = (init.method ?? "GET").toUpperCase();
    const headers = Object.fromEntries(Object.entries((init.headers as Record<string, string>) ?? {}).map(([k, v]) => [k.toLowerCase(), v]));
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    const req = { url, method, headers, body };
    this.calls.push(req);
    const h = this.routes.get(`${method} ${url}`) ?? this.routes.get(`${method} ${url.split("?")[0]}`);
    const r: Reply = h ? await h(req) : { status: 404, body: { code: "not_found", message: "no handler" } };
    const status = r.status ?? 200;
    if (r.raw !== undefined) return new Response(r.raw, { status, headers: r.headers });
    if (status === 204 || r.body === undefined) return new Response(null, { status, headers: r.headers });
    return new Response(JSON.stringify(r.body), { status, headers: { "content-type": "application/json", ...r.headers } });
  });
  install() {
    vi.stubGlobal("fetch", this.fetch);
    return this;
  }
  urls() {
    return this.calls.map((c) => c.url);
  }
}

const apiError = (status: number, code: string, message: string, extra: Partial<Reply> = {}): Reply => ({ status, body: { code, message, reasons: [{ code, message }] }, ...extra });
export const errors = {
  notSignedIn: () => apiError(401, "unauthorized", "Not signed in."),
  authFailed: () => apiError(401, "authentication_failed", "Wrong user name or password."),
  rateLimited: (retryAfter?: string) => apiError(429, "rate_limited", "Too many failed sign-ins.", retryAfter ? { headers: { "retry-after": retryAfter } } : {}),
};

type MeDoc = { language: string; is_admin?: boolean; desks: { desk_id: string; desk_name: string; roles: string[] }[]; [k: string]: unknown };

/** The contract's Me example, with changes. */
export function meExample(patch: Partial<MeDoc> = {}): MeDoc {
  return { ...example<MeDoc>("identity", "Me.admin_owner"), ...patch };
}

/** A Desk API that knows the person in `me` (or nobody, when null). */
export function deskApi(me: MeDoc | null, more: Record<string, Handler | Reply> = {}): FakeServer {
  const login = example<{ me: MeDoc }>("identity", "LoginResult.signed_in");
  return new FakeServer({
    "GET /office/api/v1/me": me ? { body: me } : errors.notSignedIn(),
    "POST /office/api/v1/auth/login": { body: { ...login, me: me ?? login.me } },
    "POST /office/api/v1/auth/logout": { status: 204 },
    ...more,
  });
}

let root: Root | null = null;
let host: HTMLElement | null = null;

export async function render(ui: ReactNode): Promise<HTMLElement> {
  await unmount();
  host = document.createElement("div");
  host.id = "root";
  document.body.appendChild(host);
  const r = createRoot(host);
  root = r;
  await act(async () => r.render(ui));
  return host;
}

export async function unmount() {
  const r = root;
  if (r) await act(async () => r.unmount());
  host?.remove();
  root = null;
  host = null;
}

/** Wait until `fn` stops throwing (or returns a truthy value), letting React and promises run between tries. */
export async function waitFor<T>(fn: () => T, timeout = 3000): Promise<NonNullable<T>> {
  const end = Date.now() + timeout;
  let last: unknown;
  for (;;) {
    try {
      const v = fn();
      if (v) return v as NonNullable<T>;
      last = new Error("falsy");
    } catch (e) {
      last = e;
    }
    if (Date.now() > end) throw last;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
}

export async function click(el: Element | null | undefined) {
  if (!el) throw new Error("click: no element");
  await act(async () => {
    (el as HTMLElement).click();
  });
}

/** Type into a React-controlled input (sets the value the way the browser does, then fires input). */
export async function type(el: Element | null | undefined, value: string) {
  if (!(el instanceof HTMLInputElement)) throw new Error("type: not an input");
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  await act(async () => {
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

export async function submit(form: Element | null | undefined) {
  if (!(form instanceof HTMLFormElement)) throw new Error("submit: not a form");
  await act(async () => {
    form.requestSubmit();
  });
}

/** Elements whose own text includes `text`. */
export function byText(text: string, scope: ParentNode = document): HTMLElement[] {
  return Array.from(scope.querySelectorAll<HTMLElement>("body *")).filter((e) => e.children.length === 0 && (e.textContent ?? "").includes(text));
}

export function go(path: string) {
  window.history.replaceState(null, "", path);
}
