import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import type { Db } from "./db.ts";

/**
 * Everything the server needs, read from the environment (systemd loads /etc/forge/forge.env).
 * Nothing here ever reaches the app or the team containers.
 */
export interface Env {
  DB: Db;
  /** The model provider's API key (MODEL_API_KEY; ANTHROPIC_API_KEY in older configs). Stays on the server: containers get a per-run token instead. */
  ANTHROPIC_API_KEY: string;
  /** "anthropic" (Messages API: Anthropic or a compatible endpoint) or "openai" (Chat Completions). See gateway.ts. */
  MODEL_PROVIDER?: string;
  /** The provider's model name for each tier; defaults to the Claude models with Anthropic. */
  MODEL_FAST?: string;
  MODEL_BUILD?: string;
  MODEL_DEEP?: string;
  /** "1" lets the app point the provider at a private/LAN address (a local Ollama or vLLM). */
  ALLOW_PRIVATE_PROVIDER?: string;
  /** "1" lets a connected MCP server live at a private/LAN address (an on-prem tool server). Link-local and cloud metadata stay refused. */
  ALLOW_PRIVATE_MCP?: string;
  /**
   * The model's context window in tokens, for a self-hosted or gateway model whose real window the server can't
   * look up (e.g. vLLM's --max-model-len). Per-tier overrides win over it. Unset: the provider's /models listing.
   */
  MODEL_CONTEXT_WINDOW?: string;
  MODEL_CONTEXT_WINDOW_FAST?: string;
  MODEL_CONTEXT_WINDOW_BUILD?: string;
  MODEL_CONTEXT_WINDOW_DEEP?: string;
  /** Most tokens one reply may use in agent runs on a non-Anthropic provider (default: 16000, at most a quarter of the window). */
  MODEL_MAX_OUTPUT_TOKENS?: string;
  /** Tiers whose model reads images and PDFs ("fast,build,deep", or "none"). Bots on other tiers may not Read them (vision.ts); with an OpenAI-compatible provider, images in tool results reach the listed tiers. */
  MODEL_VISION_TIERS?: string;
  /** Your Claude subscription (from `claude setup-token`) for Claude Code on the team machines. Optional. */
  CLAUDE_CODE_OAUTH_TOKEN?: string;
  /** The config file the server was started with; settings saved from the app go here. */
  ENV_FILE?: string;
  /** Long random token the iPhone app sends as `Authorization: Bearer <APP_TOKEN>`. */
  APP_TOKEN: string;
  /** Where teams, brain and logs live. Default /srv/forge. */
  DATA_DIR: string;
  /** "docker" (default, one container per team) or "local" (commands run directly in the team folder). */
  RUNTIME: "docker" | "local";
  /** Image for team containers. */
  WORKSPACE_IMAGE: string;
  /** The model provider's base URL (MODEL_BASE_URL). Default https://api.anthropic.com. */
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
  /** Most steps (model turns) one background run may take. Default 300. */
  RUN_MAX_TURNS?: string;
  /** Public https URL of this server (used in preview links). */
  PUBLIC_URL?: string;
  /** Host name that serves bot previews (e.g. preview.forge.example.com), kept apart from the app's origin. */
  PREVIEW_HOST?: string;
  /** The built web app (default: dist/web next to the server code). */
  WEB_DIR?: string;
  /** BotFather token: Forge answers in Telegram (telegram.ts). */
  TELEGRAM_BOT_TOKEN?: string;
  /** The Telegram user who owns this Forge (otherwise paired with /start <code>). */
  TELEGRAM_OWNER_ID?: string;
  /** Tests point this at a fake Bot API. */
  TELEGRAM_API_BASE?: string;
  /** Default spend caps (the app can change them: Settings → Safety). 0 = no cap. */
  DAILY_SPEND_USD?: string;
  HOURLY_SPEND_USD?: string;
  /** Background runs and loops at once (default 3); more wait in the queue. */
  MAX_CONCURRENT_RUNS?: string;
  /** Self-hosted web search (deploy/websearch): SearXNG for search, Crawl4AI for reading pages. */
  SEARXNG_URL?: string;
  CRAWL4AI_URL?: string;
  CRAWL4AI_API_TOKEN?: string;
  /** Forge Office: the Desk API's base URL (FORGE_DESK_URL, e.g. http://desk-api:8790). /office/api/* is forwarded to its /api/* (office.ts). Unset: Office is off. */
  DESK_URL?: string;
  /** Largest request body forwarded to the Desk API, in MB (default 100); refused with 413 while streaming. */
  OFFICE_MAX_UPLOAD_MB?: string;
  /** Delegated office work (delegate.ts): the shared folder with one subfolder per team (FORGE_OFFICE_SHARED_DIR, e.g. /srv/forge-office/shared). Unset: off. */
  OFFICE_SHARED_DIR?: string;
  /** The live sheet panel (livesheet.ts): Nextcloud's internal base URL, used to check who is signed in. Unset: the panel is refused. */
  NEXTCLOUD_INTERNAL_URL?: string;
  /** The Nextcloud file index (fileindex.ts): minutes between background refreshes (FORGE_INDEX_INTERVAL_MIN, default 15; 0 = off). */
  INDEX_INTERVAL_MIN?: string;
  /** Live co-editing (coedit.ts): ONLYOFFICE Docs as the browser reaches it (FORGE_ONLYOFFICE_URL, e.g. https://office.example.com/ds). */
  ONLYOFFICE_URL?: string;
  /** ONLYOFFICE Docs as Forge reaches it, for saved files (FORGE_ONLYOFFICE_INTERNAL_URL, e.g. http://onlyoffice). Default: ONLYOFFICE_URL. */
  ONLYOFFICE_INTERNAL_URL?: string;
  /** Forge as ONLYOFFICE Docs reaches it, for file downloads and save callbacks (FORGE_COEDIT_CALLBACK_URL, e.g. http://forge:8787). */
  COEDIT_CALLBACK_URL?: string;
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
    ANTHROPIC_API_KEY: e.MODEL_API_KEY || e.ANTHROPIC_API_KEY || "",
    MODEL_PROVIDER: e.MODEL_PROVIDER,
    MODEL_FAST: e.MODEL_FAST,
    MODEL_BUILD: e.MODEL_BUILD,
    MODEL_DEEP: e.MODEL_DEEP,
    ALLOW_PRIVATE_PROVIDER: e.FORGE_ALLOW_PRIVATE_PROVIDER,
    ALLOW_PRIVATE_MCP: e.FORGE_ALLOW_PRIVATE_MCP,
    MODEL_CONTEXT_WINDOW: e.MODEL_CONTEXT_WINDOW || undefined,
    MODEL_CONTEXT_WINDOW_FAST: e.MODEL_CONTEXT_WINDOW_FAST || undefined,
    MODEL_CONTEXT_WINDOW_BUILD: e.MODEL_CONTEXT_WINDOW_BUILD || undefined,
    MODEL_CONTEXT_WINDOW_DEEP: e.MODEL_CONTEXT_WINDOW_DEEP || undefined,
    MODEL_MAX_OUTPUT_TOKENS: e.MODEL_MAX_OUTPUT_TOKENS || undefined,
    MODEL_VISION_TIERS: e.MODEL_VISION_TIERS || undefined,
    CLAUDE_CODE_OAUTH_TOKEN: e.CLAUDE_CODE_OAUTH_TOKEN || undefined,
    APP_TOKEN: e.APP_TOKEN ?? "",
    DATA_DIR: e.FORGE_DATA_DIR ?? "/srv/forge",
    RUNTIME: e.FORGE_RUNTIME === "local" ? "local" : "docker",
    WORKSPACE_IMAGE: e.FORGE_WORKSPACE_IMAGE ?? "forge-workspace:latest",
    ANTHROPIC_BASE_URL: e.MODEL_BASE_URL || e.FORGE_UPSTREAM_URL || "https://api.anthropic.com",
    // one line in forge.env, with \n for newlines (systemd passes the escapes through as-is)
    APNS_KEY_P8: e.APNS_KEY_P8?.replace(/\\n/g, "\n"),
    APNS_KEY_ID: e.APNS_KEY_ID,
    APNS_TEAM_ID: e.APNS_TEAM_ID,
    APNS_BUNDLE_ID: e.APNS_BUNDLE_ID,
    APNS_SANDBOX: e.APNS_SANDBOX,
    GITHUB_TOKEN: e.GITHUB_TOKEN,
    RUN_BUDGET_USD: e.RUN_BUDGET_USD,
    RUN_MAX_TURNS: e.RUN_MAX_TURNS,
    PUBLIC_URL: e.FORGE_PUBLIC_URL,
    PREVIEW_HOST: e.FORGE_PREVIEW_HOST || undefined,
    WEB_DIR: e.FORGE_WEB_DIR || undefined,
    TELEGRAM_BOT_TOKEN: e.TELEGRAM_BOT_TOKEN || undefined,
    TELEGRAM_OWNER_ID: e.TELEGRAM_OWNER_ID || undefined,
    TELEGRAM_API_BASE: e.TELEGRAM_API_BASE || undefined,
    DAILY_SPEND_USD: e.FORGE_DAILY_SPEND_USD,
    HOURLY_SPEND_USD: e.FORGE_HOURLY_SPEND_USD,
    MAX_CONCURRENT_RUNS: e.FORGE_MAX_CONCURRENT_RUNS,
    SEARXNG_URL: e.FORGE_SEARXNG_URL || undefined,
    CRAWL4AI_URL: e.FORGE_CRAWL4AI_URL || undefined,
    CRAWL4AI_API_TOKEN: e.CRAWL4AI_API_TOKEN || undefined,
    DESK_URL: e.FORGE_DESK_URL || undefined,
    OFFICE_MAX_UPLOAD_MB: e.OFFICE_MAX_UPLOAD_MB || undefined,
    OFFICE_SHARED_DIR: e.FORGE_OFFICE_SHARED_DIR || undefined,
    NEXTCLOUD_INTERNAL_URL: e.NEXTCLOUD_INTERNAL_URL || undefined,
    INDEX_INTERVAL_MIN: e.FORGE_INDEX_INTERVAL_MIN || undefined,
    ONLYOFFICE_URL: e.FORGE_ONLYOFFICE_URL || undefined,
    ONLYOFFICE_INTERNAL_URL: e.FORGE_ONLYOFFICE_INTERNAL_URL || undefined,
    COEDIT_CALLBACK_URL: e.FORGE_COEDIT_CALLBACK_URL || undefined,
    ENV_FILE: e.FORGE_ENV_FILE ?? "/etc/forge/forge.env",
  };
}

/** Set one KEY=value line in the config file (created 0600 if missing), keeping everything else. */
export function saveEnvValue(path: string, key: string, value: string): void {
  if (/[\r\n]/.test(value)) throw new Error("value must be one line");
  let text = "";
  try {
    text = readFileSync(path, "utf8");
  } catch {
    // new file
  }
  const line = `${key}=${value}`;
  const re = new RegExp(`^${key}=.*$`, "m");
  text = re.test(text) ? text.replace(re, () => line) : `${text.trimEnd()}${text.trim() ? "\n" : ""}${line}\n`;
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, text, { mode: 0o600 });
  chmodSync(path, 0o600);
}
