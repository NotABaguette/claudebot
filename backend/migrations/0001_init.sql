-- Forge backend schema (Cloudflare D1 / SQLite)

CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- Bots mirrored from the app. json holds the app's Bot record.
CREATE TABLE IF NOT EXISTS bots (
  id TEXT PRIMARY KEY,
  json TEXT NOT NULL,
  agent_id TEXT,
  agent_version INTEGER,
  memory_store_id TEXT,
  updated_at TEXT NOT NULL
);

-- Chats (1:1 or group). json holds title, bot_ids, lead_id, goal, repo.
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY,
  json TEXT NOT NULL,
  lead_agent_id TEXT,
  lead_agent_version INTEGER,
  team_store_id TEXT,
  updated_at TEXT NOT NULL
);

-- Cloud runs (Managed Agents sessions) started by the app, routines, or the Coach.
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,              -- session id
  chat_id TEXT NOT NULL,
  bot_id TEXT,                      -- bot that speaks for the run (the lead in group runs)
  solo_bot_id TEXT,                 -- set when the user ran one bot of a group on its own
  kind TEXT NOT NULL,               -- run | routine
  status TEXT NOT NULL,             -- running | idle | done | failed
  title TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  ingested_until TEXT               -- last session event id copied into the feed
);
CREATE INDEX IF NOT EXISTS runs_chat ON runs(chat_id);

CREATE TABLE IF NOT EXISTS routines (
  id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  bot_id TEXT,
  solo_bot_id TEXT,
  deployment_id TEXT NOT NULL,
  name TEXT NOT NULL,
  cron TEXT NOT NULL,
  timezone TEXT NOT NULL,
  prompt TEXT NOT NULL,
  paused INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

-- Everything the app should pull: cloud messages, handoffs, status, learning entries.
CREATE TABLE IF NOT EXISTS feed (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id TEXT,
  kind TEXT NOT NULL,               -- message | handoff | status | page | learning
  json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
  token TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);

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
  content TEXT,                     -- proposed/applied content
  prev_content TEXT,                -- content before the change (null = did not exist)
  memory_id TEXT,
  version_id TEXT,                  -- memory version created by the change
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

-- Which skill versions a reply used (so feedback lands on the right version).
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
  rating INTEGER NOT NULL,          -- 1 | -1 | 0
  correction TEXT,
  created_at TEXT NOT NULL
);
