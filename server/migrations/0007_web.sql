-- Web app sign-in: one row per browser session. Only a hash of the cookie value is stored.
CREATE TABLE IF NOT EXISTS web_sessions (
  id_hash TEXT PRIMARY KEY,
  token_fp TEXT NOT NULL,          -- fingerprint of the APP_TOKEN it was created with: a new token ends every session
  created_at TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  expires_at TEXT NOT NULL,        -- sliding (30 days)
  hard_expires_at TEXT NOT NULL,   -- never extended (90 days)
  ua TEXT,
  ip TEXT
);

-- Bots and chats deleted on the server stay deleted: a later sync from the iPhone can't bring them back.
CREATE TABLE IF NOT EXISTS deleted (
  kind TEXT NOT NULL,              -- bot | chat
  id TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (kind, id)
);
