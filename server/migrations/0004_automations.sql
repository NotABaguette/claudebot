-- Always-on: one-off and agent-made schedules, heartbeats that remember, and webhook triggers.
ALTER TABLE routines ADD COLUMN run_at TEXT;                                  -- one-off time (ISO); deleted after it fires
ALTER TABLE routines ADD COLUMN created_by TEXT NOT NULL DEFAULT 'user';      -- user | agent | heartbeat | goal
ALTER TABLE routines ADD COLUMN continue_thread INTEGER NOT NULL DEFAULT 0;   -- resume the last run's session
ALTER TABLE routines ADD COLUMN last_run_id TEXT;
ALTER TABLE routines ADD COLUMN source_run_id TEXT;                           -- the run that scheduled it (agent)

CREATE TABLE IF NOT EXISTS triggers (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  solo_bot_id TEXT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'generic',   -- generic | github
  secret TEXT NOT NULL,                   -- shown once; key or HMAC secret
  prompt TEXT NOT NULL,
  events TEXT,                            -- JSON list of accepted events ("push", "pull_request.closed"); null = all
  enabled INTEGER NOT NULL DEFAULT 1,
  budget_usd REAL,
  rate_per_hour INTEGER NOT NULL DEFAULT 30,
  fired INTEGER NOT NULL DEFAULT 0,
  last_fired TEXT,
  created_at TEXT NOT NULL
);

-- Each delivery: for dedupe, the hourly limit and the app's list.
CREATE TABLE IF NOT EXISTS trigger_events (
  id TEXT PRIMARY KEY,
  trigger_id TEXT NOT NULL,
  delivery_id TEXT,
  at TEXT NOT NULL,
  event TEXT,
  status TEXT NOT NULL,                   -- started | ignored | skipped | rejected
  run_id TEXT,
  summary TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS trigger_events_delivery ON trigger_events(trigger_id, delivery_id);
CREATE INDEX IF NOT EXISTS trigger_events_at ON trigger_events(trigger_id, at);
