-- Forge server schema (SQLite via node:sqlite)

CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- Bots mirrored from the app. json holds the app's Bot record.
CREATE TABLE IF NOT EXISTS bots (
  id TEXT PRIMARY KEY,
  json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Chats (1:1 or group). json holds title, botIds, leadId, goal, repo.
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY,
  json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Cloud runs: an agent session working on the team's machine.
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  bot_id TEXT,                      -- bot that speaks for the run (the lead in group runs)
  solo_bot_id TEXT,                 -- set when the user ran one bot of a group on its own
  kind TEXT NOT NULL,               -- run | routine
  status TEXT NOT NULL,             -- running | waiting | done | failed | budget | stopped
  title TEXT,
  session_id TEXT,                  -- agent session id (for replies)
  cost_usd REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS runs_chat ON runs(chat_id);

-- Everything a run showed, so the app can replay it.
CREATE TABLE IF NOT EXISTS run_events (
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  json TEXT NOT NULL,
  PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS routines (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  bot_id TEXT,
  solo_bot_id TEXT,
  name TEXT NOT NULL,
  cron TEXT NOT NULL,
  timezone TEXT NOT NULL,
  prompt TEXT NOT NULL,
  budget_usd REAL,
  paused INTEGER NOT NULL DEFAULT 0,
  last_fired TEXT,                  -- minute key of the last firing (dedupe)
  created_at TEXT NOT NULL
);

-- Everything the app should pull: cloud messages, handoffs, status, approvals, learning entries.
CREATE TABLE IF NOT EXISTS feed (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id TEXT,
  kind TEXT NOT NULL,
  json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
  token TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);

-- Risky commands waiting for the user's Allow / Deny.
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  run_id TEXT,
  bot_id TEXT,
  tool TEXT NOT NULL,
  command TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL,             -- pending | allowed | denied | expired
  created_at TEXT NOT NULL,
  decided_at TEXT
);

-- The brain: memory and skill files live on disk; every change is kept here as a version.
CREATE TABLE IF NOT EXISTS memory_versions (
  id TEXT PRIMARY KEY,
  store TEXT NOT NULL,
  path TEXT NOT NULL,
  memory_id TEXT NOT NULL,
  operation TEXT NOT NULL,          -- created | modified | deleted
  content TEXT,
  redacted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS memver_mem ON memory_versions(memory_id);
CREATE INDEX IF NOT EXISTS memver_store ON memory_versions(store, path);

-- Learning feed: every memory/skill change, applied or pending.
CREATE TABLE IF NOT EXISTS learning (
  id TEXT PRIMARY KEY,
  bot_id TEXT,
  chat_id TEXT,
  source TEXT NOT NULL,             -- bot | coach | cloud | consolidate | rollback
  kind TEXT NOT NULL,               -- memory | skill
  action TEXT NOT NULL,             -- upsert | delete
  store TEXT NOT NULL,              -- store name (you, skills, team-x, bot-x)
  path TEXT NOT NULL,
  content TEXT,
  prev_content TEXT,
  memory_id TEXT,
  version_id TEXT,
  reason TEXT,
  status TEXT NOT NULL,             -- pending | applied | undone | rejected | forgotten
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS learning_created ON learning(created_at);

-- Skill performance per version, for keep-only-what-helps.
CREATE TABLE IF NOT EXISTS skill_stats (
  skill TEXT NOT NULL,
  version_id TEXT NOT NULL,
  prev_version_id TEXT,
  uses INTEGER NOT NULL DEFAULT 0,
  ups INTEGER NOT NULL DEFAULT 0,
  downs INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY (skill, version_id)
);

CREATE TABLE IF NOT EXISTS skill_uses (
  message_id TEXT NOT NULL,
  skill TEXT NOT NULL,
  version_id TEXT NOT NULL,
  PRIMARY KEY (message_id, skill)
);

CREATE TABLE IF NOT EXISTS feedback (
  message_id TEXT PRIMARY KEY,
  chat_id TEXT,
  bot_id TEXT,
  rating INTEGER NOT NULL,
  correction TEXT,
  created_at TEXT NOT NULL
);
