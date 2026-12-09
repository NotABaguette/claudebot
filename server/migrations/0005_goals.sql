-- Standing goals: an outcome a chat's team keeps working toward, measured by a metric over time.
CREATE TABLE IF NOT EXISTS goals (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  title TEXT NOT NULL,
  outcome TEXT,                           -- what success looks like, in words
  metric TEXT NOT NULL,                   -- what is measured ("weekly signups")
  unit TEXT,
  target REAL,
  direction TEXT NOT NULL DEFAULT 'up',   -- up: higher is better; down: lower is better
  cadence TEXT NOT NULL,                  -- cron for the review run
  timezone TEXT NOT NULL,
  budget_usd REAL,
  value REAL,                             -- latest reported value
  status TEXT NOT NULL DEFAULT 'active',  -- active | paused | met | archived
  routine_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS goals_chat ON goals(chat_id);

-- Every measurement, with the evidence the bot gave for it.
CREATE TABLE IF NOT EXISTS goal_values (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  goal_id TEXT NOT NULL,
  at TEXT NOT NULL,
  value REAL NOT NULL,
  evidence TEXT NOT NULL,
  run_id TEXT,
  bot TEXT
);
CREATE INDEX IF NOT EXISTS goal_values_goal ON goal_values(goal_id, at);
