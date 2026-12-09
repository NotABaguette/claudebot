-- The server's copy of chat threads for the fast lane when it runs on the server (Telegram).
-- Each entry is a LaneEntry (chatlane.ts): bot turns keep the exact messages, so history replays byte-for-byte.
CREATE TABLE IF NOT EXISTS lane_entries (
  chat_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  id TEXT NOT NULL,
  json TEXT NOT NULL,
  PRIMARY KEY (chat_id, seq)
);
CREATE INDEX IF NOT EXISTS lane_entries_id ON lane_entries(chat_id, id);

-- A chat's Library (save_page).
CREATE TABLE IF NOT EXISTS pages (
  chat_id TEXT NOT NULL,
  title TEXT NOT NULL,
  markdown TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (chat_id, title)
);

-- Which Forge chat a Telegram chat (a group or the private chat) talks to.
CREATE TABLE IF NOT EXISTS tg_links (
  tg_chat_id TEXT PRIMARY KEY,
  chat_id TEXT NOT NULL,
  kind TEXT NOT NULL,                -- group | private
  title TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tg_links_chat ON tg_links(chat_id);

-- Telegram messages the bot sent, so replies and buttons find the entry, run or bot behind them.
CREATE TABLE IF NOT EXISTS tg_messages (
  tg_chat_id TEXT NOT NULL,
  message_id INTEGER NOT NULL,
  chat_id TEXT,
  entry_id TEXT,
  run_id TEXT,
  bot_id TEXT,
  at TEXT NOT NULL,
  PRIMARY KEY (tg_chat_id, message_id)
);
