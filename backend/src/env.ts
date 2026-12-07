export interface Env {
  DB: D1Database;
  /** Anthropic API key (wrangler secret). Never sent to the app. */
  ANTHROPIC_API_KEY: string;
  /** Long random token the iPhone app sends as `Authorization: Bearer <APP_TOKEN>`. */
  APP_TOKEN: string;
  /** whsec_... secret from Console -> Manage -> Webhooks. */
  ANTHROPIC_WEBHOOK_SIGNING_KEY?: string;
  /** Apple Push Notification service (optional: without it, results show when the app opens). */
  APNS_KEY_P8?: string;
  APNS_KEY_ID?: string;
  APNS_TEAM_ID?: string;
  APNS_BUNDLE_ID?: string;
  /** "true" for development builds (sandbox APNs host). */
  APNS_SANDBOX?: string;
  /** Optional GitHub token for mounting project repos in cloud runs. */
  GITHUB_TOKEN?: string;
  /** Default dollar cap per cloud run, e.g. "2". */
  RUN_BUDGET_USD?: string;
}
