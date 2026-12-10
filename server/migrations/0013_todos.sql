-- A chat's open work: what the user asked for that has not been delivered yet. The bots keep it with their todo
-- tool, every background task a bot starts is put on it, and the open items ride in at the start of each turn.
CREATE TABLE IF NOT EXISTS todos (
  chat_id TEXT NOT NULL,
  n INTEGER NOT NULL,          -- its number in this chat: people and bots say "#3"
  title TEXT NOT NULL,
  status TEXT NOT NULL,        -- open | waiting (on the user) | done | dropped
  owner TEXT,                  -- the bot responsible
  run_id TEXT,                 -- the background run working on it, if any
  note TEXT,                   -- where it stands, or how it ended
  created_by TEXT NOT NULL,    -- bot | user | auto (made for a background task the bot started without naming an item)
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  closed_at TEXT,
  PRIMARY KEY (chat_id, n)
);
CREATE INDEX IF NOT EXISTS todos_status ON todos(chat_id, status);
CREATE INDEX IF NOT EXISTS todos_run ON todos(run_id);
