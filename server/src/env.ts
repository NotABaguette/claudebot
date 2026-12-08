import { readFileSync } from "node:fs";
import type { Db } from "./db.ts";

/**
 * Everything the server needs, read from the environment (systemd loads /etc/forge/forge.env).
 * Nothing here ever reaches the app or the team containers.
 */
export interface Env {
  DB: Db;
  /** Anthropic API key. Stays on the server: containers get a per-run token instead. */
  ANTHROPIC_API_KEY: string;
  /** Long random token the iPhone app sends as `Authorization: Bearer <APP_TOKEN>`. */
  APP_TOKEN: string;
  /** Where teams, brain and logs live. Default /srv/forge. */
  DATA_DIR: string;
  /** "docker" (default, one container per team) or "local" (commands run directly in the team folder). */
  RUNTIME: "docker" | "local";
  /** Image for team containers. */
  WORKSPACE_IMAGE: string;
  /** Upstream Messages API (override only for tests). */
  ANTHROPIC_BASE_URL: string;
  /** Apple Push Notification service (optional: without it, results show when the app opens). */
  APNS_KEY_P8?: string;
  APNS_KEY_ID?: string;
  APNS_TEAM_ID?: string;
  APNS_BUNDLE_ID?: string;
  /** "true" for development builds (sandbox APNs host). */
  APNS_SANDBOX?: string;
  /** Optional token for cloning private project repos into /workspace/repo. */
  GITHUB_TOKEN?: string;
  /** Default dollar cap per cloud run, e.g. "2". */
  RUN_BUDGET_USD?: string;
  /** Public https URL of this server (used in preview links). */
  PUBLIC_URL?: string;
}

/** Load KEY=VALUE lines from a file into process.env (without overriding what's already set). */
export function loadEnvFile(path: string): void {
  let text: string;
  try {
    text = readFileSync(path, "utf8");
  } catch {
    return;
  }
  for (const line of text.split("\n")) {
    const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/.exec(line);
    if (!m || line.trim().startsWith("#")) continue;
    let v = m[2];
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
    if (process.env[m[1]] === undefined) process.env[m[1]] = v.replace(/\\n/g, "\n");
  }
}

export function envFromProcess(db: Db, e: NodeJS.ProcessEnv = process.env): Env {
  return {
    DB: db,
    ANTHROPIC_API_KEY: e.ANTHROPIC_API_KEY ?? "",
    APP_TOKEN: e.APP_TOKEN ?? "",
    DATA_DIR: e.FORGE_DATA_DIR ?? "/srv/forge",
    RUNTIME: e.FORGE_RUNTIME === "local" ? "local" : "docker",
    WORKSPACE_IMAGE: e.FORGE_WORKSPACE_IMAGE ?? "forge-workspace:latest",
    ANTHROPIC_BASE_URL: e.FORGE_UPSTREAM_URL ?? "https://api.anthropic.com",
    // one line in forge.env, with \n for newlines (systemd passes the escapes through as-is)
    APNS_KEY_P8: e.APNS_KEY_P8?.replace(/\\n/g, "\n"),
    APNS_KEY_ID: e.APNS_KEY_ID,
    APNS_TEAM_ID: e.APNS_TEAM_ID,
    APNS_BUNDLE_ID: e.APNS_BUNDLE_ID,
    APNS_SANDBOX: e.APNS_SANDBOX,
    GITHUB_TOKEN: e.GITHUB_TOKEN,
    RUN_BUDGET_USD: e.RUN_BUDGET_USD,
    PUBLIC_URL: e.FORGE_PUBLIC_URL,
  };
}
