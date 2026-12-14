-- Live co-editing through ONLYOFFICE Docs (coedit.ts, docs/office/COEDIT.md).
CREATE TABLE IF NOT EXISTS coedit_sessions (
  id TEXT PRIMARY KEY,
  path TEXT NOT NULL,            -- from the shared folder's root, like /Finance/budget.xlsx
  doc_key TEXT NOT NULL UNIQUE,  -- ONLYOFFICE's document key: everyone with this key co-edits one session
  base_etag TEXT NOT NULL,       -- the Nextcloud ETag the next save is guarded with (If-Match)
  status TEXT NOT NULL,          -- open | closed | conflict
  users TEXT NOT NULL DEFAULT '[]',   -- who is in it now (from ONLYOFFICE's status-1 callbacks)
  names TEXT NOT NULL DEFAULT '{}',   -- user id -> display name, from the configs Forge issued
  opened_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  closed_at TEXT,
  note TEXT,
  versions INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS coedit_sessions_path ON coedit_sessions(path, status);
CREATE TABLE IF NOT EXISTS coedit_queue (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  path TEXT NOT NULL,
  chat_id TEXT,
  bot_id TEXT,
  author TEXT NOT NULL,
  op TEXT NOT NULL,              -- xlsx_edit | write_text
  payload TEXT NOT NULL,
  base_etag TEXT,                -- the ETag the bot read the file at
  status TEXT NOT NULL,          -- queued | applied | conflict | failed
  note TEXT,
  created_at TEXT NOT NULL,
  applied_at TEXT
);
CREATE INDEX IF NOT EXISTS coedit_queue_path ON coedit_queue(path, status);
