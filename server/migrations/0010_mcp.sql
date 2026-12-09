-- MCP connections, in use: which bots and chats get them, which tools the user approved, and how each tool runs.
ALTER TABLE connections ADD COLUMN kind TEXT NOT NULL DEFAULT 'remote';   -- remote (later: stdio in a team machine)
ALTER TABLE connections ADD COLUMN origin TEXT NOT NULL DEFAULT 'user';   -- user | plugin | bot
ALTER TABLE connections ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE connections ADD COLUMN bot_ids TEXT;                          -- JSON list; NULL: every bot
ALTER TABLE connections ADD COLUMN tools_json TEXT;                       -- the server's last tools/list
ALTER TABLE connections ADD COLUMN approved_json TEXT;                    -- {tool: hash of what the user approved}
ALTER TABLE connections ADD COLUMN modes_json TEXT;                       -- {tool: allow | ask | off}
ALTER TABLE connections ADD COLUMN command_json TEXT;                     -- stdio servers (later)

-- OAuth sign-ins in progress: the state sent to the authorization server, and which connection it is for.
CREATE TABLE IF NOT EXISTS oauth_states (
  state TEXT PRIMARY KEY,
  connection_id TEXT NOT NULL,
  created_at TEXT NOT NULL
);
