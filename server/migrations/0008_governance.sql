-- Phase 5: secrets the server adds to team machines' outgoing requests, each team's internet policy,
-- live block/ask rules, remote MCP connections, and chat-history summaries.

-- Write-only credentials. The value is encrypted (AES-256-GCM, vault.ts) and never returned; the egress proxy
-- adds it to requests for the listed hosts, so code on the team machine never sees it.
CREATE TABLE IF NOT EXISTS secrets (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  hosts TEXT NOT NULL,             -- JSON array of host names (exact, or *.example.com)
  scheme TEXT NOT NULL,            -- bearer | basic | header
  header TEXT,                     -- header name for scheme=header
  value_enc TEXT NOT NULL,
  chat_id TEXT,                    -- NULL: every team
  created_at TEXT NOT NULL,
  last_used TEXT
);

-- What a team machine may reach. A chat with no row is a new team: allowlist (deny by default).
CREATE TABLE IF NOT EXISTS egress_policy (
  chat_id TEXT PRIMARY KEY,
  mode TEXT NOT NULL,              -- open | allowlist
  hosts TEXT NOT NULL DEFAULT '[]',
  presets TEXT NOT NULL DEFAULT '["packages","github"]',
  updated_at TEXT NOT NULL
);
-- Teams that existed before this release keep the open internet they had.
INSERT OR IGNORE INTO egress_policy (chat_id, mode, hosts, presets, updated_at)
  SELECT id, 'open', '[]', '["packages","github"]', strftime('%Y-%m-%dT%H:%M:%fZ', 'now') FROM chats;

-- Your own rules, read at every decision: block or ask before commands, hosts or tools that match.
CREATE TABLE IF NOT EXISTS rules (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,              -- command | host | tool
  pattern TEXT NOT NULL,
  action TEXT NOT NULL,            -- block | ask
  bot_id TEXT,                     -- NULL: every bot
  note TEXT,
  created_at TEXT NOT NULL
);

-- Remote MCP servers. Runs reach them only through this server, which adds the credential.
CREATE TABLE IF NOT EXISTS connections (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,              -- tool prefix: mcp__<name>__<tool>
  url TEXT NOT NULL,
  auth TEXT NOT NULL,              -- none | bearer | oauth
  chat_id TEXT,                    -- NULL: every chat
  secret_enc TEXT,                 -- bearer key, or the OAuth state (tokens, client) as encrypted JSON
  status TEXT NOT NULL,            -- connected | needs_auth | error
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS connections_name ON connections (name);

-- Chat compaction: one running summary per bot per chat. History replays from the summary, then the
-- turns after `upto_id`. The thread itself is never changed.
CREATE TABLE IF NOT EXISTS lane_summaries (
  chat_id TEXT NOT NULL,
  bot_id TEXT NOT NULL,
  upto_id TEXT NOT NULL,
  text TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (chat_id, bot_id)
);
