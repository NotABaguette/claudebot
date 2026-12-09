-- Skills as folders (SKILL.md plus scripts, reference files and an optional tool server), installable packs,
-- and the signals bots improve from.

-- A skill's whole folder at one version: what undo and "keep only what helps" restore.
CREATE TABLE IF NOT EXISTS skill_snapshots (
  version_id TEXT PRIMARY KEY,      -- sv_<hash of the folder>
  skill TEXT NOT NULL,
  files_json TEXT NOT NULL,         -- {relative path: content}
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS skill_snapshots_skill ON skill_snapshots (skill);

ALTER TABLE learning ADD COLUMN files_json TEXT;        -- a skill change: the whole proposed folder
ALTER TABLE learning ADD COLUMN prev_version_id TEXT;   -- the folder version it replaced
ALTER TABLE learning ADD COLUMN meta_json TEXT;         -- e.g. the tools a skill's server offers

-- Skill packs installed from a repository (read-only reference copies under skills/.packs/<id>/).
CREATE TABLE IF NOT EXISTS packs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  commit_sha TEXT,
  skills_json TEXT NOT NULL,        -- [{name, description, dir}] installed from it
  servers_json TEXT,                -- MCP servers the pack suggests
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Problems bots report about their task or environment (a tool that fails, a missing credential...).
CREATE TABLE IF NOT EXISTS problems (
  id TEXT PRIMARY KEY,
  chat_id TEXT,
  run_id TEXT,
  bot TEXT,
  what TEXT NOT NULL,
  details TEXT,
  status TEXT NOT NULL DEFAULT 'open',   -- open | reviewed | dismissed
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS problems_chat ON problems (chat_id, created_at);

-- How each connected tool is doing.
CREATE TABLE IF NOT EXISTS tool_stats (
  tool TEXT PRIMARY KEY,            -- mcp__<connection>__<tool>
  calls INTEGER NOT NULL DEFAULT 0,
  errors INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  last_used TEXT
);
