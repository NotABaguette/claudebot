-- A team's own daily compute budget (meter.ts): USD of real model spend in any 24 hours, NULL for no limit.
-- Kept in its own column, not the chat JSON, so a client that saves the team without knowing about it keeps it.
ALTER TABLE chats ADD COLUMN daily_usd REAL;
CREATE INDEX IF NOT EXISTS spend_chat_at ON spend(chat_id, at);
